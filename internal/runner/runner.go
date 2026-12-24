package runner

import (
	"context"
	"errors"
	"fmt"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"time"

	"github.com/eeetechen/cpp-ticket/internal/cppclient"
	"github.com/eeetechen/cpp-ticket/internal/models"
	"github.com/eeetechen/cpp-ticket/internal/notify"
	"github.com/eeetechen/cpp-ticket/internal/protocol"
	"github.com/eeetechen/cpp-ticket/internal/store"
)

const (
	MaxLogLines       = 2000
	LogThrottleWindow = 2 * time.Second
)

// ClientAPI abstracts the native AllCPP client for easy unit testing.
type ClientAPI interface {
	Credentials() models.Credentials
	Now() time.Time
	ClockInfo() (source string, offset time.Duration, ntpRTT time.Duration)
	SyncTime(force bool) string
	SyncUser(ctx context.Context) (models.Credentials, error)
	GetTicketData(ctx context.Context, eventID int64) (models.TicketData, time.Duration, error)
	Purchase(ctx context.Context, ticketID int64, count int, purchaserIDs []int64) (models.OrderReceipt, time.Duration, error)
}

func NowText() string {
	return time.Now().In(models.CNLocation).Format("15:04:05.000")
}

func isTerminalError(message string) bool {
	for _, hint := range protocol.TerminalMessageHints {
		if strings.Contains(message, hint) {
			return true
		}
	}
	return false
}

// TaskMetrics tracks real-time execution diagnostics for a single ticket worker.
type TaskMetrics struct {
	Attempts        int     `json:"attempts"`
	CongestionCount int     `json:"congestionCount"`
	SoldOutCount    int     `json:"soldOutCount"`
	LastRTTMS       float64 `json:"lastRttMs"`
	AvgRTTMS        float64 `json:"avgRttMs"`
	ClockSource     string  `json:"clockSource"`
	ClockOffsetMS   float64 `json:"clockOffsetMs"`
}

type TaskStatus struct {
	TicketTypeID int64             `json:"ticketTypeId"`
	TicketName   string            `json:"ticketName"`
	State        string            `json:"state"`
	Metrics      TaskMetrics       `json:"metrics"`
	Result       *models.RunResult `json:"result,omitempty"`
}

type Snapshot struct {
	State   string             `json:"state"`
	Logs    string             `json:"logs"`
	LogLen  int                `json:"logLen"`
	Result  *models.RunResult  `json:"result,omitempty"`
	Results []models.RunResult `json:"results"`
	Tasks   []TaskStatus       `json:"tasks"`
}

// TicketRunner executes one ticket-buying task inside its own goroutine.
type TicketRunner struct {
	config    models.RunConfig
	client    ClientAPI
	store     *store.Store
	logFn     func(string)
	onMetrics func(TaskMetrics)
	notifier  *notify.Notifier

	ticketName      string
	attempts        int
	congestionCount int
	soldOutCount    int
	totalRTT        time.Duration
	rttSamples      int
	lastRTT         time.Duration
	lastError       string
	lastErrorLog    time.Time
	rateLimitStreak int
	pollWaiting     bool
}

func NewTicketRunner(
	cfg models.RunConfig,
	client ClientAPI,
	st *store.Store,
	logFn func(string),
	onMetrics func(TaskMetrics),
	notifier *notify.Notifier,
) *TicketRunner {
	n := cfg.Normalized()
	name := n.TicketName
	if name == "" {
		name = fmt.Sprintf("%d", n.TicketTypeID)
	}
	if logFn == nil {
		logFn = func(string) {}
	}
	return &TicketRunner{
		config:     n,
		client:     client,
		store:      st,
		logFn:      logFn,
		onMetrics:  onMetrics,
		notifier:   notifier,
		ticketName: name,
	}
}

func (r *TicketRunner) snapshotMetrics() TaskMetrics {
	src, off, _ := r.client.ClockInfo()
	avgMS := 0.0
	if r.rttSamples > 0 {
		avgMS = float64(r.totalRTT.Microseconds()) / float64(r.rttSamples) / 1000.0
	}
	return TaskMetrics{
		Attempts:        r.attempts,
		CongestionCount: r.congestionCount,
		SoldOutCount:    r.soldOutCount,
		LastRTTMS:       float64(r.lastRTT.Microseconds()) / 1000.0,
		AvgRTTMS:        avgMS,
		ClockSource:     src,
		ClockOffsetMS:   float64(off.Microseconds()) / 1000.0,
	}
}

func (r *TicketRunner) emitMetrics() {
	if r.onMetrics != nil {
		r.onMetrics(r.snapshotMetrics())
	}
}

func (r *TicketRunner) recordRTT(d time.Duration) {
	if d <= 0 {
		return
	}
	r.lastRTT = d
	r.totalRTT += d
	r.rttSamples++
}

func (r *TicketRunner) Run(ctx context.Context) models.RunResult {
	started := time.Now()
	res, err := r.run(ctx, started)
	if err == nil {
		return res
	}
	if errors.Is(err, context.Canceled) {
		return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false)
	}
	if ce, ok := cppclient.AsCppError(err); ok {
		switch ce.Kind {
		case cppclient.ErrKindChallenge:
			instruction := "请到 cp.allcpp.cn 或 CPP App 手动完成人机校验，然后重新登录再试。本工具不会绕过验证码。"
			if strings.Contains(ce.Message, "答题") {
				instruction = "请到 cp.allcpp.cn 或 CPP App 完成答题，账号转为正式用户后再重新开始。本工具不会代答。"
			}
			return r.finish(ctx, false, "blocked", ce.Message+"。"+instruction, started, nil, "", false)
		case cppclient.ErrKindAuth, cppclient.ErrKindLimit:
			return r.finish(ctx, false, "failed", ce.Message, started, nil, "", false)
		case cppclient.ErrKindNetwork:
			if ce.Uncertain {
				return r.finish(ctx, false, "uncertain",
					ce.Message+"。下单请求结果不确定，为避免重复下单已停止；请立即到「我的票单 → 待付款」核实。",
					started, nil, "", true)
			}
			return r.finish(ctx, false, "failed", ce.Message, started, nil, "", false)
		case cppclient.ErrKindProtocol:
			if ce.Uncertain {
				return r.finish(ctx, false, "uncertain",
					ce.Message+"。下单响应无法确认，为避免重复下单已停止；请立即到「我的票单 → 待付款」核实。",
					started, nil, "", true)
			}
			return r.finish(ctx, false, "failed", ce.Message, started, nil, "", false)
		default:
			return r.finish(ctx, false, "failed", ce.Message, started, nil, "", false)
		}
	}
	r.logFn(fmt.Sprintf("未预期错误：%v", err))
	return r.finish(ctx, false, "failed", fmt.Sprintf("运行失败：%v", err), started, nil, "", false)
}

func (r *TicketRunner) finish(
	ctx context.Context,
	success bool,
	state string,
	message string,
	started time.Time,
	order *models.OrderReceipt,
	paymentFile string,
	uncertain bool,
) models.RunResult {
	var orderID int64
	if order != nil {
		orderID = order.OrderID
	}
	result := models.RunResult{
		Success:        success,
		State:          state,
		Message:        message,
		Order:          order,
		OrderID:        orderID,
		PaymentFile:    paymentFile,
		ElapsedSeconds: time.Since(started).Seconds(),
		Attempts:       r.attempts,
		Uncertain:      uncertain,
		TicketTypeID:   r.config.TicketTypeID,
		TicketName:     r.ticketName,
	}
	r.emitMetrics()
	if r.notifier != nil {
		notifyCtx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		r.notifier.NotifyState(notifyCtx, result.State)
	}
	_ = ctx
	return result
}

func (r *TicketRunner) run(ctx context.Context, started time.Time) (models.RunResult, error) {
	cfg := r.config
	if !r.client.Credentials().IsLoggedIn() {
		return models.RunResult{}, &cppclient.CppError{Kind: cppclient.ErrKindAuth, Message: "请先在首页「账号与通知」中登录 AllCPP 账号"}
	}
	if cfg.EventID <= 0 || cfg.TicketTypeID <= 0 {
		return models.RunResult{}, &cppclient.CppError{Kind: cppclient.ErrKindAPI, Message: "请先加载活动并选择票档"}
	}

	r.logFn("正在验证登录状态")
	creds, err := r.client.SyncUser(ctx)
	if err != nil {
		return models.RunResult{}, err
	}
	if creds.AccountStatus == 2 {
		return models.RunResult{}, &cppclient.CppError{Kind: cppclient.ErrKindChallenge, Message: "该账号尚未完成答题，无法购票"}
	}
	r.logFn(creds.SafeSummary())

	r.logFn(fmt.Sprintf("加载活动 %d 的票档", cfg.EventID))
	var ticketData models.TicketData
	for {
		var rtt time.Duration
		ticketData, rtt, err = r.client.GetTicketData(ctx, cfg.EventID)
		r.recordRTT(rtt)
		if err == nil {
			r.resetRateLimitBackoff()
			break
		}
		if errors.Is(err, context.Canceled) {
			return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
		}
		if ce, ok := cppclient.AsCppError(err); ok {
			switch ce.Kind {
			case cppclient.ErrKindCongestion:
				r.congestionCount++
				r.noteError(fmt.Sprintf("加载票档通道拥挤：%s，保持自定义间隔 %dms 重试", ce.Message, cfg.IntervalMS))
				if !r.sleepContext(ctx, time.Duration(cfg.IntervalMS)*time.Millisecond) {
					return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
				}
				continue
			case cppclient.ErrKindRateLimit:
				r.noteError(fmt.Sprintf("加载票档被限流：%s", ce.Message))
				if !r.handleRateLimitWait(ctx) {
					return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
				}
				continue
			case cppclient.ErrKindNetwork:
				r.noteError(fmt.Sprintf("加载票档网络异常：%s", ce.Message))
				if !r.sleepContext(ctx, time.Duration(cfg.IntervalMS)*time.Millisecond) {
					return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
				}
				continue
			}
		}
		return models.RunResult{}, err
	}

	ticket, found := ticketData.Find(cfg.TicketTypeID)
	if !found {
		return models.RunResult{}, &cppclient.CppError{Kind: cppclient.ErrKindAPI, Message: "所选票档已不存在，请重新加载票档"}
	}
	if ticket.Name != "" {
		r.ticketName = ticket.Name
	}
	eventName := cfg.EventName
	if eventName == "" {
		eventName = ticketData.Event.Name
	}
	r.logFn(fmt.Sprintf("活动：%s；票档：%s；单价 ¥%s；数量 %d；实测接口 RTT %.1fms",
		nonEmpty(eventName, fmt.Sprintf("%d", cfg.EventID)),
		r.ticketName, ticket.PriceYuan, cfg.Count, float64(r.lastRTT.Microseconds())/1000.0))

	if ticket.PurchaseNum > 0 && (ticket.PurchaseNum-ticket.LockNum) < cfg.Count {
		return models.RunResult{}, &cppclient.CppError{
			Kind: cppclient.ErrKindLimit,
			Message: fmt.Sprintf("该票档每人限购 %d 张，当前已锁定/购买 %d 张，无法再买 %d 张",
				ticket.PurchaseNum, ticket.LockNum, cfg.Count),
		}
	}
	if ticket.RealnameAuth && len(cfg.PurchaserIDs) != cfg.Count {
		return models.RunResult{}, &cppclient.CppError{
			Kind:    cppclient.ErrKindAPI,
			Message: fmt.Sprintf("该票档需要实名观演人，请选择恰好 %d 位购票人", cfg.Count),
		}
	}
	if len(cfg.PurchaserIDs) > cfg.Count {
		return models.RunResult{}, &cppclient.CppError{Kind: cppclient.ErrKindAPI, Message: "选择的购票人数量多于购票数量"}
	}

	targetMS, err := r.resolveStartMS(cfg, ticket)
	if err != nil {
		return models.RunResult{}, &cppclient.CppError{Kind: cppclient.ErrKindAPI, Message: err.Error()}
	}

	// Calibrate NTP immediately when waiting more than 3 seconds.
	if targetMS > r.client.Now().UnixMilli()+3000 {
		r.calibrateClock(false)
	}

	if targetMS > 0 {
		advNote := ""
		if cfg.AdvanceMS > 0 {
			advNote = fmt.Sprintf("（提前 %dms 发射）", cfg.AdvanceMS)
		}
		r.logFn(fmt.Sprintf("计划开售时间：%s%s", models.FormatTimeMS(targetMS, true), advNote))

		// Re-calibrate NTP at T-15s before drop to prevent clock drift over long waits (fixes 400ms+ late launch!).
		recalTarget := targetMS - 15_000
		if recalTarget > r.client.Now().UnixMilli()+20_000 {
			if stopped := r.waitUntil(ctx, recalTarget); stopped {
				return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
			}
			r.calibrateClock(true)
		}

		if cfg.SubmitAtStart && cfg.WarmupSeconds > 0 {
			var stopped bool
			targetMS, stopped, err = r.prestartRefresh(ctx, targetMS)
			if err != nil {
				return models.RunResult{}, err
			}
			if stopped {
				return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
			}
		}

		fireTargetMS := targetMS - int64(cfg.AdvanceMS)
		if stopped := r.waitUntil(ctx, fireTargetMS); stopped {
			return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
		}
		r.logFn("开售时间已到，进入极速提交阶段")
	} else {
		r.logFn("计划开售时间：立即开始（未设置开售时间）")
	}

	deadline := time.Now().Add(time.Duration(cfg.DurationMinutes) * time.Minute)
	r.logFn(fmt.Sprintf("开始抢票：固定间隔 %dms（通道拥挤不退避），最长运行 %d 分钟", cfg.IntervalMS, cfg.DurationMinutes))

	interval := time.Duration(cfg.IntervalMS) * time.Millisecond

	for {
		if ctx.Err() != nil {
			return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
		}
		if !time.Now().Before(deadline) {
			msg := r.lastError
			if msg == "" {
				msg = "达到最长运行时间，仍未抢到票"
			}
			return r.finish(ctx, false, "failed", msg, started, nil, "", false), nil
		}

		cycleStart := time.Now()

		// Stock-poll mode (回流/捡漏模式)
		if !cfg.SubmitAtStart {
			td, rtt, pollErr := r.client.GetTicketData(ctx, cfg.EventID)
			r.recordRTT(rtt)
			r.emitMetrics()
			if pollErr != nil {
				if errors.Is(pollErr, context.Canceled) {
					return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
				}
				if ce, ok := cppclient.AsCppError(pollErr); ok {
					switch ce.Kind {
					case cppclient.ErrKindAuth, cppclient.ErrKindChallenge:
						return models.RunResult{}, ce
					case cppclient.ErrKindCongestion:
						r.congestionCount++
						r.noteError(fmt.Sprintf("余票查询通道拥挤：%s（保持 %dms 间隔）", ce.Message, cfg.IntervalMS))
						if !r.paceRemaining(ctx, cycleStart, interval) {
							return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
						}
						continue
					case cppclient.ErrKindRateLimit:
						r.noteError(fmt.Sprintf("余票查询被限流：%s", ce.Message))
						if !r.handleRateLimitWait(ctx) {
							return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
						}
						continue
					default:
						r.noteError(fmt.Sprintf("余票查询异常：%s", ce.Message))
						if !r.paceRemaining(ctx, cycleStart, interval) {
							return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
						}
						continue
					}
				}
				r.noteError(fmt.Sprintf("余票查询失败：%v", pollErr))
				if !r.paceRemaining(ctx, cycleStart, interval) {
					return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
				}
				continue
			}
			r.resetRateLimitBackoff()
			current, ok := td.Find(cfg.TicketTypeID)
			if !ok {
				return r.finish(ctx, false, "failed", "所选票档已不存在", started, nil, "", false), nil
			}
			ticket = current
			if !ticket.IsOnSale(r.client.Now().UnixMilli()) {
				r.noteError("开售检测：接口尚未开售，等待中")
				r.pollWaiting = true
				if !r.paceRemaining(ctx, cycleStart, interval) {
					return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
				}
				continue
			}
			if ticket.Remainder < cfg.Count {
				r.noteError(fmt.Sprintf("开售检测：已进入售票时段，当前余票 %d，等待放票", ticket.Remainder))
				r.pollWaiting = true
				if !r.paceRemaining(ctx, cycleStart, interval) {
					return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
				}
				continue
			}
			if r.pollWaiting {
				r.logFn(fmt.Sprintf("开售检测：检测到已开售且余票 %d 充足，立即提交订单", ticket.Remainder))
				r.pollWaiting = false
			}
		}

		// Submit order attempt
		r.attempts++
		if r.attempts <= 5 || r.attempts%20 == 0 {
			extra := ""
			if !cfg.SubmitAtStart && ticket.Remainder >= 0 {
				extra = fmt.Sprintf("（当前余票 %d）", ticket.Remainder)
			}
			r.logFn(fmt.Sprintf("第 %d 次提交订单%s", r.attempts, extra))
		}

		receipt, rtt, purchaseErr := r.client.Purchase(ctx, cfg.TicketTypeID, cfg.Count, cfg.PurchaserIDs)
		r.recordRTT(rtt)
		r.emitMetrics()

		if purchaseErr != nil {
			if errors.Is(purchaseErr, context.Canceled) {
				return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
			}
			if ce, ok := cppclient.AsCppError(purchaseErr); ok {
				switch ce.Kind {
				case cppclient.ErrKindCongestion:
					// CORE REQUIREMENT: NEVER backoff on channel congestion ("通道拥挤")!
					// Maintain strict fixed-rate custom interval.
					r.congestionCount++
					r.resetRateLimitBackoff()
					r.noteError(fmt.Sprintf("%s（不退避，保持 %dms 间隔，RTT %.0fms）",
						ce.Message, cfg.IntervalMS, float64(rtt.Microseconds())/1000.0))
					r.emitMetrics()
					if !r.paceRemaining(ctx, cycleStart, interval) {
						return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
					}
					continue
				case cppclient.ErrKindNotStarted:
					r.resetRateLimitBackoff()
					r.noteError(fmt.Sprintf("开售检测：%s，继续重试", nonEmpty(ce.Message, "开票时间未到")))
					if !r.paceRemaining(ctx, cycleStart, interval) {
						return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
					}
					continue
				case cppclient.ErrKindSoldOut:
					r.soldOutCount++
					r.resetRateLimitBackoff()
					r.noteError(fmt.Sprintf("开售检测：%s，继续重试", nonEmpty(ce.Message, "当前无票")))
					r.emitMetrics()
					if !r.paceRemaining(ctx, cycleStart, interval) {
						return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
					}
					continue
				case cppclient.ErrKindRateLimit:
					if cfg.BackoffOnRateLimit {
						r.noteError(fmt.Sprintf("%s（限流退避）", ce.Message))
						if !r.handleRateLimitWait(ctx) {
							return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
						}
					} else {
						r.noteError(fmt.Sprintf("%s（保持 %dms 间隔）", ce.Message, cfg.IntervalMS))
						if !r.paceRemaining(ctx, cycleStart, interval) {
							return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
						}
					}
					continue
				case cppclient.ErrKindChallenge, cppclient.ErrKindAuth, cppclient.ErrKindLimit:
					return models.RunResult{}, ce
				case cppclient.ErrKindProtocol, cppclient.ErrKindNetwork:
					if ce.Uncertain {
						return models.RunResult{}, ce
					}
					r.resetRateLimitBackoff()
					r.noteError(ce.Message)
					if !r.paceRemaining(ctx, cycleStart, interval) {
						return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
					}
					continue
				case cppclient.ErrKindAPI:
					if strings.Contains(ce.Message, "答题") || strings.Contains(ce.Message, "请先完成") {
						return models.RunResult{}, &cppclient.CppError{Kind: cppclient.ErrKindChallenge, Message: ce.Message}
					}
					if isTerminalError(ce.Message) {
						return models.RunResult{}, ce
					}
					r.resetRateLimitBackoff()
					r.noteError(ce.Message)
					if !r.paceRemaining(ctx, cycleStart, interval) {
						return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
					}
					continue
				}
			}
			r.noteError(purchaseErr.Error())
			if !r.paceRemaining(ctx, cycleStart, interval) {
				return r.finish(ctx, false, "stopped", "已停止", started, nil, "", false), nil
			}
			continue
		}

		// Order succeeded! Write private 0600 payment handoff file and stop this ticket worker.
		paymentFile := r.savePaymentFile(receipt)
		r.logFn(fmt.Sprintf("原生 App 下单成功（第 %d 次尝试，RTT %.1fms）", r.attempts, float64(rtt.Microseconds())/1000.0))
		r.logFn("请立刻打开手机官方 CPP App →「我的票单」→「待付款」完成支付；本工具不会自动付款")
		if receipt.OrderID > 0 {
			r.logFn(fmt.Sprintf("订单号：%d，请在订单关闭前完成支付", receipt.OrderID))
		} else {
			r.logFn("接口未返回数字订单号，请直接用官方 CPP App 的「待付款」核对并支付")
		}
		if paymentFile == "" {
			r.logFn("本地支付信息文件未生成，但订单已创建；请直接以官方 App 为准")
		}
		return r.finish(ctx, true, "success", "下单成功，请尽快完成支付", started, &receipt, paymentFile, false), nil
	}
}

func (r *TicketRunner) calibrateClock(force bool) {
	source := r.client.SyncTime(force)
	_, offset, ntpRTT := r.client.ClockInfo()
	r.emitMetrics()
	if source == "ntp" {
		r.logFn(fmt.Sprintf("时间校准：NTP 多样本校准完成（偏差 %+.3fs，NTP RTT %.1fms）",
			offset.Seconds(), float64(ntpRTT.Microseconds())/1000.0))
	} else {
		r.logFn(fmt.Sprintf("时间校准：%s（NTP 不可用，使用本机/HTTP 时间兜底）", source))
	}
}

func (r *TicketRunner) resolveStartMS(cfg models.RunConfig, ticket models.TicketType) (int64, error) {
	if cfg.StartTime != "" {
		return models.ParseStartTime(cfg.StartTime)
	}
	return ticket.SellStartMS, nil
}

func (r *TicketRunner) prestartRefresh(ctx context.Context, targetMS int64) (int64, bool, error) {
	cfg := r.config
	warmupMS := int64(cfg.WarmupSeconds) * 1000
	if warmupMS <= 0 {
		return targetMS, false, nil
	}
	manualStart := cfg.StartTime != ""
	for {
		if ctx.Err() != nil {
			return targetMS, true, nil
		}
		remaining := targetMS - r.client.Now().UnixMilli()
		if remaining <= 0 {
			return targetMS, false, nil
		}
		if remaining > warmupMS+500 {
			if stopped := r.waitUntil(ctx, targetMS-warmupMS); stopped {
				return targetMS, true, nil
			}
		}
		remSec := float64(targetMS-r.client.Now().UnixMilli()) / 1000.0
		if remSec < 0 {
			remSec = 0
		}
		r.logFn(fmt.Sprintf("开售复检与连接预热：距计划时间 %.1f 秒，刷新票档并保持 TLS 长连接", remSec))
		td, rtt, err := r.client.GetTicketData(ctx, cfg.EventID)
		r.recordRTT(rtt)
		r.emitMetrics()
		if err != nil {
			if errors.Is(err, context.Canceled) {
				return targetMS, true, nil
			}
			if ce, ok := cppclient.AsCppError(err); ok && ce.Kind == cppclient.ErrKindAuth {
				return targetMS, false, ce
			}
			r.noteError(fmt.Sprintf("开售复检异常：%v，保留原计划时间继续等待", err))
			return targetMS, false, nil
		}
		current, ok := td.Find(cfg.TicketTypeID)
		if !ok {
			r.noteError("开售复检未找到所选票档，保留原计划时间继续等待")
			return targetMS, false, nil
		}
		refreshed := current.SellStartMS
		if refreshed > 0 && refreshed > targetMS+1000 {
			r.logFn(fmt.Sprintf("开售复检：官方票档开售时间调整为 %s，继续等待", models.FormatTimeMS(refreshed, true)))
			targetMS = refreshed
			continue
		}
		if manualStart && refreshed > 0 && refreshed < targetMS-1000 {
			r.logFn(fmt.Sprintf("开售复检：接口仍显示较早的上一波时间，保留手动计划时间 %s（TLS 已预热，RTT %.1fms）",
				models.FormatTimeMS(targetMS, true), float64(rtt.Microseconds())/1000.0))
			return targetMS, false, nil
		}
		if refreshed > 0 && refreshed < targetMS-1000 {
			r.logFn(fmt.Sprintf("开售复检：官方开售时间提前到 %s，按新时间执行", models.FormatTimeMS(refreshed, true)))
			targetMS = refreshed
			continue
		}
		r.logFn(fmt.Sprintf("开售复检完成：票档有效，开售时间未变（TLS 已预热，RTT %.1fms）", float64(rtt.Microseconds())/1000.0))
		return targetMS, false, nil
	}
}

// waitUntil sleeps down to targetMS with smart countdown logging and sub-millisecond spin-wait.
func (r *TicketRunner) waitUntil(ctx context.Context, targetMS int64) bool {
	var lastLog time.Time
	for {
		if ctx.Err() != nil {
			return true
		}
		remaining := time.Duration(targetMS-r.client.Now().UnixMilli()) * time.Millisecond
		// Compute exact nanosecond remainder from calibrated Now()
		targetWall := time.UnixMilli(targetMS)
		remaining = targetWall.Sub(r.client.Now())
		if remaining <= 0 {
			return false
		}

		// Smart countdown log throttling so long waits never drown out startup/NTP logs.
		var logEvery time.Duration
		switch {
		case remaining > 5*time.Minute:
			logEvery = 60 * time.Second
		case remaining > 15*time.Second:
			logEvery = 10 * time.Second
		case remaining > 5*time.Second:
			logEvery = 5 * time.Second
		default:
			logEvery = 1 * time.Second
		}
		if remaining >= 800*time.Millisecond && (lastLog.IsZero() || time.Since(lastLog) >= logEvery) {
			r.logFn(fmt.Sprintf("距开售还有 %.1f 秒", remaining.Seconds()))
			lastLog = time.Now()
		}

		var wait time.Duration
		switch {
		case remaining > time.Second:
			wait = remaining - 250*time.Millisecond
			if wait > time.Second {
				wait = time.Second
			}
		case remaining > 50*time.Millisecond:
			wait = remaining - 15*time.Millisecond
			if wait > 50*time.Millisecond {
				wait = 50 * time.Millisecond
			}
		case remaining > 3*time.Millisecond:
			wait = remaining - 2*time.Millisecond
			if wait < time.Millisecond {
				wait = time.Millisecond
			}
		default:
			// Sub-3ms spin-wait yields scheduler without OS timer overshoot (<0.5ms precision).
			runtime.Gosched()
			continue
		}

		if !r.sleepContext(ctx, wait) {
			return true
		}
	}
}

// paceRemaining maintains a fixed-rate interval measured from cycleStart.
func (r *TicketRunner) paceRemaining(ctx context.Context, cycleStart time.Time, interval time.Duration) bool {
	remaining := interval - time.Since(cycleStart)
	if remaining <= 0 {
		return ctx.Err() == nil
	}
	return r.sleepContext(ctx, remaining)
}

func (r *TicketRunner) sleepContext(ctx context.Context, d time.Duration) bool {
	if d <= 0 {
		return ctx.Err() == nil
	}
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return false
	case <-timer.C:
		return true
	}
}

func (r *TicketRunner) handleRateLimitWait(ctx context.Context) bool {
	r.rateLimitStreak++
	delay := time.Duration(1<<min(r.rateLimitStreak-1, 3)) * time.Second
	if delay > 8*time.Second {
		delay = 8 * time.Second
	}
	r.logFn(fmt.Sprintf("触发显式限流，退避 %.0f 秒后重试", delay.Seconds()))
	return r.sleepContext(ctx, delay)
}

func (r *TicketRunner) resetRateLimitBackoff() {
	r.rateLimitStreak = 0
}

func (r *TicketRunner) noteError(message string) {
	now := time.Now()
	if message != r.lastError || now.Sub(r.lastErrorLog) >= LogThrottleWindow {
		r.logFn("下单未成功：" + message)
		r.lastError = message
		r.lastErrorLog = now
	}
}

func (r *TicketRunner) savePaymentFile(receipt models.OrderReceipt) string {
	if r.store == nil {
		return ""
	}
	var filename string
	if receipt.OrderID > 0 {
		filename = fmt.Sprintf("app_order_%d.json", receipt.OrderID)
	} else {
		filename = fmt.Sprintf("app_order_%d_%d.json", r.config.TicketTypeID, time.Now().UnixMilli())
	}
	target := filepath.Join(r.store.PayDir(), filename)
	payload := map[string]any{
		"created_at": time.Now().In(models.CNLocation).Format(time.RFC3339),
		"protocol":   "app-ios",
		"channel":    receipt.Channel,
		"order_id":   receipt.OrderID,
		"order_info": receipt.PayPayload,
		"message":    receipt.Message,
		"raw":        receipt.Raw,
	}
	if err := store.AtomicWriteJSON(target, payload, true); err != nil {
		r.logFn(fmt.Sprintf("生成本地支付文件失败，但订单已创建：%v", err))
		return ""
	}
	return target
}

func nonEmpty(v, fallback string) string {
	if strings.TrimSpace(v) != "" {
		return v
	}
	return fallback
}

// ---------------------------------------------------------------------------
// RunManager orchestrates one or more concurrent TicketRunners and broadcasts SSE snapshots.
// ---------------------------------------------------------------------------

type ClientFactory func() ClientAPI
type NotifierFactory func(logFn func(string)) *notify.Notifier

type RunManager struct {
	store           *store.Store
	notifierFactory NotifierFactory

	mu      sync.Mutex
	state   string
	running bool
	logs    []string
	result  *models.RunResult
	results []models.RunResult
	tasks   []TaskStatus
	cancel  context.CancelFunc

	subMu sync.Mutex
	subs  map[chan Snapshot]struct{}
}

func NewRunManager(st *store.Store, nf NotifierFactory) *RunManager {
	return &RunManager{
		store:           st,
		notifierFactory: nf,
		state:           "idle",
		logs:            make([]string, 0, 256),
		results:         []models.RunResult{},
		tasks:           []TaskStatus{},
		subs:            make(map[chan Snapshot]struct{}),
	}
}

func (m *RunManager) IsRunning() bool {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.running
}

func (m *RunManager) Log(message string) {
	line := fmt.Sprintf("[%s] %s", NowText(), message)
	m.mu.Lock()
	if len(m.logs) >= MaxLogLines {
		copy(m.logs, m.logs[1:])
		m.logs[len(m.logs)-1] = line
	} else {
		m.logs = append(m.logs, line)
	}
	snap := m.snapshotLocked()
	m.mu.Unlock()
	m.broadcast(snap)
}

func (m *RunManager) Snapshot() Snapshot {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.snapshotLocked()
}

func (m *RunManager) snapshotLocked() Snapshot {
	tasksCopy := make([]TaskStatus, len(m.tasks))
	copy(tasksCopy, m.tasks)
	resultsCopy := make([]models.RunResult, 0, len(m.tasks))
	for _, t := range m.tasks {
		if t.Result != nil {
			resultsCopy = append(resultsCopy, *t.Result)
		}
	}
	var resCopy *models.RunResult
	if m.result != nil {
		c := *m.result
		resCopy = &c
	}
	return Snapshot{
		State:   m.state,
		Logs:    strings.Join(m.logs, "\n"),
		LogLen:  len(m.logs),
		Result:  resCopy,
		Results: resultsCopy,
		Tasks:   tasksCopy,
	}
}

func (m *RunManager) Subscribe() chan Snapshot {
	ch := make(chan Snapshot, 16)
	m.subMu.Lock()
	m.subs[ch] = struct{}{}
	m.subMu.Unlock()
	return ch
}

func (m *RunManager) Unsubscribe(ch chan Snapshot) {
	m.subMu.Lock()
	delete(m.subs, ch)
	m.subMu.Unlock()
}

func (m *RunManager) broadcast(snap Snapshot) {
	m.subMu.Lock()
	defer m.subMu.Unlock()
	for ch := range m.subs {
		select {
		case ch <- snap:
		default:
			// Drop stale frame if subscriber is slow, then push latest.
			select {
			case <-ch:
			default:
			}
			select {
			case ch <- snap:
			default:
			}
		}
	}
}

func (m *RunManager) StartMany(configs []models.RunConfig, factory ClientFactory) error {
	if len(configs) == 0 {
		return errors.New("至少需要选择一个票档")
	}
	normalized := make([]models.RunConfig, len(configs))
	for i, c := range configs {
		normalized[i] = c.Normalized()
	}

	m.mu.Lock()
	if m.running {
		m.mu.Unlock()
		return errors.New("当前已有抢票任务在运行")
	}
	ctx, cancel := context.WithCancel(context.Background())
	m.running = true
	m.state = "running"
	m.logs = m.logs[:0]
	m.result = nil
	m.results = []models.RunResult{}
	m.tasks = make([]TaskStatus, len(normalized))
	for i, c := range normalized {
		name := c.TicketName
		if name == "" {
			name = fmt.Sprintf("%d", c.TicketTypeID)
		}
		m.tasks[i] = TaskStatus{
			TicketTypeID: c.TicketTypeID,
			TicketName:   name,
			State:        "running",
		}
	}
	m.cancel = cancel
	snap := m.snapshotLocked()
	m.mu.Unlock()
	m.broadcast(snap)

	go m.runBatch(ctx, cancel, normalized, factory)
	return nil
}

func (m *RunManager) Stop() bool {
	m.mu.Lock()
	if !m.running || m.cancel == nil {
		m.mu.Unlock()
		return false
	}
	cancel := m.cancel
	m.mu.Unlock()

	cancel()
	m.Log("收到停止请求；若下单请求已发出，将等待该请求返回")
	return true
}

func (m *RunManager) runOne(
	ctx context.Context,
	cancelAll context.CancelFunc,
	index int,
	cfg models.RunConfig,
	factory ClientFactory,
	prefixed bool,
) models.RunResult {
	label := cfg.TicketName
	if label == "" {
		label = fmt.Sprintf("%d", cfg.TicketTypeID)
	}
	logFn := m.Log
	if prefixed {
		logFn = func(msg string) {
			m.Log(fmt.Sprintf("[%s] %s", label, msg))
		}
	}
	var notifier *notify.Notifier
	if m.notifierFactory != nil {
		notifier = m.notifierFactory(logFn)
	}
	client := factory()
	onMetrics := func(metrics TaskMetrics) {
		m.mu.Lock()
		if index < len(m.tasks) {
			m.tasks[index].Metrics = metrics
		}
		snap := m.snapshotLocked()
		m.mu.Unlock()
		m.broadcast(snap)
	}

	tr := NewTicketRunner(cfg, client, m.store, logFn, onMetrics, notifier)
	res := tr.Run(ctx)
	state := res.State
	if state == "" {
		if res.Success {
			state = "success"
		} else {
			state = "failed"
		}
	}

	m.mu.Lock()
	if index < len(m.tasks) {
		if res.TicketName != "" {
			m.tasks[index].TicketName = res.TicketName
		}
		m.tasks[index].State = state
		rc := res
		m.tasks[index].Result = &rc
	}
	snap := m.snapshotLocked()
	m.mu.Unlock()
	m.broadcast(snap)

	if state == "blocked" {
		cancelAll()
	}
	if prefixed {
		switch {
		case res.Success:
			logFn("下单成功，请尽快支付")
		case state == "stopped":
			logFn("已停止")
		default:
			logFn("结束：" + res.Message)
		}
	}
	return res
}

func (m *RunManager) runBatch(
	ctx context.Context,
	cancel context.CancelFunc,
	configs []models.RunConfig,
	factory ClientFactory,
) {
	defer cancel()

	results := make([]models.RunResult, len(configs))
	if len(configs) == 1 {
		results[0] = m.runOne(ctx, cancel, 0, configs[0], factory, false)
	} else {
		names := make([]string, len(configs))
		for i, c := range configs {
			names[i] = nonEmpty(c.TicketName, fmt.Sprintf("%d", c.TicketTypeID))
		}
		m.Log(fmt.Sprintf("同时启动 %d 个票档并发抢票：%s", len(configs), strings.Join(names, "、")))
		var wg sync.WaitGroup
		for i, cfg := range configs {
			wg.Add(1)
			go func(idx int, c models.RunConfig) {
				defer wg.Done()
				results[idx] = m.runOne(ctx, cancel, idx, c, factory, true)
			}(i, cfg)
		}
		wg.Wait()
	}

	agg, aggState := summarizeResults(results)
	m.mu.Lock()
	m.results = results
	m.result = &agg
	m.state = aggState
	m.running = false
	m.cancel = nil
	snap := m.snapshotLocked()
	m.mu.Unlock()
	m.broadcast(snap)

	if aggState == "stopped" {
		m.Log("流程结束：已停止")
	} else {
		m.Log("流程结束：" + agg.Message)
	}
}

func summarizeResults(results []models.RunResult) (models.RunResult, string) {
	if len(results) == 1 {
		only := results[0]
		state := only.State
		if state == "" {
			if only.Success {
				state = "success"
			} else {
				state = "failed"
			}
		}
		return only, state
	}
	var succeeded, uncertain, blocked, stopped []models.RunResult
	totalAttempts := 0
	maxElapsed := 0.0
	for _, r := range results {
		totalAttempts += r.Attempts
		if r.ElapsedSeconds > maxElapsed {
			maxElapsed = r.ElapsedSeconds
		}
		if r.Success {
			succeeded = append(succeeded, r)
		}
		switch r.State {
		case "uncertain":
			uncertain = append(uncertain, r)
		case "blocked":
			blocked = append(blocked, r)
		case "stopped":
			stopped = append(stopped, r)
		}
	}
	total := len(results)
	var state, msg string
	switch {
	case len(succeeded) == total:
		state = "success"
		msg = fmt.Sprintf("全部 %d 个票档下单成功，请尽快在官方 App 完成支付", total)
	case len(succeeded) > 0:
		state = "success"
		names := make([]string, len(succeeded))
		for i, r := range succeeded {
			names[i] = nonEmpty(r.TicketName, fmt.Sprintf("%d", r.TicketTypeID))
		}
		msg = fmt.Sprintf("已成功 %d/%d 个票档（%s）；另有 %d 个未成功，请核对",
			len(succeeded), total, strings.Join(names, "、"), total-len(succeeded))
	case len(uncertain) > 0:
		state = "uncertain"
		msg = "有票档下单结果不确定，请立即到官方 App「待付款」核实，勿重复提交"
	case len(blocked) > 0:
		state = "blocked"
		msg = blocked[0].Message
	case len(stopped) == total:
		state = "stopped"
		msg = "已停止"
	default:
		state = "failed"
		msg = "全部票档均未抢到，请查看日志"
	}

	var firstOrder *models.OrderReceipt
	var firstOrderID int64
	if len(succeeded) > 0 {
		firstOrder = succeeded[0].Order
		firstOrderID = succeeded[0].OrderID
	}
	return models.RunResult{
		Success:        len(succeeded) > 0,
		State:          state,
		Message:        msg,
		Order:          firstOrder,
		OrderID:        firstOrderID,
		Attempts:       totalAttempts,
		ElapsedSeconds: maxElapsed,
		Uncertain:      len(uncertain) > 0,
	}, state
}
