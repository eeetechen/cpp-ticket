package server

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"net"
	"net/http"
	"path"
	"strings"
	"sync"
	"time"

	"github.com/eeetechen/cpp-ticket/internal/cppclient"
	"github.com/eeetechen/cpp-ticket/internal/models"
	"github.com/eeetechen/cpp-ticket/internal/notify"
	"github.com/eeetechen/cpp-ticket/internal/protocol"
	"github.com/eeetechen/cpp-ticket/internal/runner"
	"github.com/eeetechen/cpp-ticket/internal/store"
)

// Server wires the REST API, SSE stream, and embedded Vue SPA.
type Server struct {
	Store     *store.Store
	Runner    *runner.RunManager
	Transport *http.Transport
	StaticFS  fs.FS

	authMu          sync.Mutex
	pendingAuth     *cppclient.AuthClient
	pendingPhone    string
	clientFactory   func() runner.ClientAPI
	newAuthClientFn func(protocol.AppDeviceProfile) *cppclient.AuthClient
}

func New(st *store.Store, staticFS fs.FS) *Server {
	transport := cppclient.NewSharedTransport()
	s := &Server{
		Store:     st,
		Transport: transport,
		StaticFS:  staticFS,
	}
	s.clientFactory = func() runner.ClientAPI {
		return cppclient.NewClient(s.Store.LoadCredentials(), s.Store.LoadAppProfile(), s.Transport)
	}
	s.newAuthClientFn = cppclient.NewAuthClient
	s.Runner = runner.NewRunManager(st, func(logFn func(string)) *notify.Notifier {
		return notify.NewNotifier(s.Store.LoadNotificationConfig(), logFn)
	})
	return s
}

func (s *Server) newAppClient() *cppclient.Client {
	return cppclient.NewClient(s.Store.LoadCredentials(), s.Store.LoadAppProfile(), s.Transport)
}

func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()

	// System & bootstrap
	mux.HandleFunc("GET /api/bootstrap", s.handleBootstrap)

	// Authentication (native SMS + Cookie fallback; HAR login intentionally removed)
	mux.HandleFunc("POST /api/auth/sms/send", s.handleSendSMS)
	mux.HandleFunc("POST /api/auth/sms/login", s.handleLoginSMS)
	mux.HandleFunc("POST /api/auth/cookie", s.handleImportCookie)
	mux.HandleFunc("POST /api/auth/verify", s.handleVerifyAccount)
	mux.HandleFunc("POST /api/auth/logout", s.handleLogout)

	// Notifications
	mux.HandleFunc("GET /api/notifications", s.handleGetNotifications)
	mux.HandleFunc("PUT /api/notifications", s.handleSaveNotifications)
	mux.HandleFunc("POST /api/notifications/test", s.handleTestNotifications)

	// Events, tickets, purchasers
	mux.HandleFunc("POST /api/events/load", s.handleLoadEvent)
	mux.HandleFunc("GET /api/purchasers", s.handleGetPurchasers)

	// Ticket runner
	mux.HandleFunc("POST /api/run/start", s.handleStartRun)
	mux.HandleFunc("POST /api/run/stop", s.handleStopRun)
	mux.HandleFunc("GET /api/run/snapshot", s.handleRunSnapshot)
	mux.HandleFunc("GET /api/run/stream", s.handleRunStream)

	// Embedded Vue SPA (all non-API routes)
	mux.Handle("/", s.spaHandler())

	return withCORS(mux)
}

func withCORS(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		origin := r.Header.Get("Origin")
		if strings.HasPrefix(origin, "http://127.0.0.1:") || strings.HasPrefix(origin, "http://localhost:") {
			w.Header().Set("Access-Control-Allow-Origin", origin)
			w.Header().Set("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
			w.Header().Set("Access-Control-Allow-Headers", "Content-Type")
		}
		if r.Method == http.MethodOptions {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		next.ServeHTTP(w, r)
	})
}

func (s *Server) spaHandler() http.Handler {
	if s.StaticFS == nil {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			http.Error(w, "Frontend assets not embedded. Run ./build.sh first.", http.StatusServiceUnavailable)
		})
	}
	fileServer := http.FileServer(http.FS(s.StaticFS))
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if strings.HasPrefix(r.URL.Path, "/api/") {
			writeError(w, http.StatusNotFound, "API endpoint not found")
			return
		}
		cleanPath := strings.TrimPrefix(path.Clean(r.URL.Path), "/")
		if cleanPath == "" || cleanPath == "." {
			cleanPath = "index.html"
		}
		if f, err := s.StaticFS.Open(cleanPath); err == nil {
			_ = f.Close()
			fileServer.ServeHTTP(w, r)
			return
		}
		// SPA history fallback -> index.html
		indexBytes, err := fs.ReadFile(s.StaticFS, "index.html")
		if err != nil {
			http.Error(w, "Frontend build missing index.html. Run ./build.sh first.", http.StatusServiceUnavailable)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write(indexBytes)
	})
}

// ---------------------------------------------------------------------------
// JSON helpers
// ---------------------------------------------------------------------------

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func writeError(w http.ResponseWriter, status int, msg string) {
	writeJSON(w, status, map[string]any{"ok": false, "error": msg})
}

func decodeBody(r *http.Request, dst any) error {
	defer r.Body.Close()
	dec := json.NewDecoder(http.MaxBytesReader(nil, r.Body, 1<<20))
	return dec.Decode(dst)
}

// ---------------------------------------------------------------------------
// Bootstrap
// ---------------------------------------------------------------------------

func (s *Server) handleBootstrap(w http.ResponseWriter, r *http.Request) {
	creds := s.Store.LoadCredentials()
	notifyCfg := s.Store.LoadNotificationConfig()
	settings := s.Store.LoadSettings()

	writeJSON(w, http.StatusOK, map[string]any{
		"ok":             true,
		"appName":        protocol.AppName,
		"version":        protocol.AppVersion,
		"dataDir":        s.Store.Root,
		"loginUrl":       protocol.LoginURL,
		"userTicketsUrl": protocol.UserTicketsURL,
		"limits": map[string]int{
			"defaultIntervalMs":      protocol.DefaultIntervalMS,
			"minIntervalMs":          protocol.MinIntervalMS,
			"maxIntervalMs":          protocol.MaxIntervalMS,
			"defaultDurationMinutes": protocol.DefaultDurationMinutes,
			"maxDurationMinutes":     protocol.MaxDurationMinutes,
			"defaultWarmupSeconds":   protocol.DefaultWarmupSeconds,
			"maxWarmupSeconds":       protocol.MaxWarmupSeconds,
			"defaultAdvanceMs":       protocol.DefaultAdvanceMS,
			"maxAdvanceMs":           protocol.MaxAdvanceMS,
		},
		"account": creds.PublicView(),
		"notifications": map[string]any{
			"config":  notifyCfg,
			"summary": notifyCfg.ChannelSummary(),
			"remotes": notifyCfg.RemoteNames(),
			"issues":  notifyCfg.ValidationIssues(),
		},
		"settings": settings,
		"run":      s.Runner.Snapshot(),
	})
}

// ---------------------------------------------------------------------------
// Auth handlers
// ---------------------------------------------------------------------------

func (s *Server) handleSendSMS(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Phone   string `json:"phone"`
		Country string `json:"country"`
	}
	if err := decodeBody(r, &body); err != nil {
		writeError(w, http.StatusBadRequest, "请求参数无效")
		return
	}
	phone := strings.TrimSpace(body.Phone)
	country := strings.TrimSpace(body.Country)
	if phone == "" {
		writeError(w, http.StatusBadRequest, "请输入手机号")
		return
	}

	auth := s.newAuthClientFn(s.Store.LoadAppProfile())
	if err := auth.Bootstrap(r.Context()); err != nil {
		writeError(w, http.StatusBadGateway, "初始化原生登录失败："+err.Error())
		return
	}
	exists, err := auth.CheckPhone(r.Context(), phone, country)
	if err != nil {
		writeError(w, http.StatusBadGateway, "检查手机号失败："+err.Error())
		return
	}
	if !exists {
		writeError(w, http.StatusBadRequest, "没有查到该手机号对应的已注册账号，请检查手机号")
		return
	}
	msg, err := auth.SendSMSCode(r.Context(), phone, country)
	if err != nil {
		writeError(w, http.StatusBadGateway, "验证码发送失败："+err.Error())
		return
	}

	s.authMu.Lock()
	s.pendingAuth = auth
	s.pendingPhone = phone
	s.authMu.Unlock()

	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      true,
		"message": fmt.Sprintf("已按原生 App 流程向 %s 发送验证码（%s）。请尽快输入验证码，不要连续点击发送。", models.MaskPhone(phone), msg),
	})
}

func (s *Server) handleLoginSMS(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Phone   string `json:"phone"`
		Code    string `json:"code"`
		Country string `json:"country"`
	}
	if err := decodeBody(r, &body); err != nil {
		writeError(w, http.StatusBadRequest, "请求参数无效")
		return
	}
	phone := strings.TrimSpace(body.Phone)
	code := strings.TrimSpace(body.Code)
	country := strings.TrimSpace(body.Country)
	if phone == "" || code == "" {
		writeError(w, http.StatusBadRequest, "请输入手机号和验证码")
		return
	}

	s.authMu.Lock()
	var auth *cppclient.AuthClient
	if s.pendingPhone == phone && s.pendingAuth != nil {
		auth = s.pendingAuth
	}
	s.authMu.Unlock()

	if auth == nil {
		auth = s.newAuthClientFn(s.Store.LoadAppProfile())
		if err := auth.Bootstrap(r.Context()); err != nil {
			writeError(w, http.StatusBadGateway, "原生登录初始化失败："+err.Error())
			return
		}
	}

	creds, err := auth.LoginWithCode(r.Context(), phone, code, country)
	if err != nil {
		writeError(w, http.StatusBadRequest, "短信登录失败："+err.Error())
		return
	}

	verifier := cppclient.NewClient(creds, auth.Profile, s.Transport)
	verified, err := verifier.SyncUser(r.Context())
	if err != nil {
		writeError(w, http.StatusBadGateway, "短信登录态校验失败："+err.Error())
		return
	}

	if err := s.Store.SaveCredentials(verified); err != nil {
		writeError(w, http.StatusInternalServerError, "保存登录态失败："+err.Error())
		return
	}
	_ = s.Store.SaveAppProfile(auth.Profile)

	s.authMu.Lock()
	s.pendingAuth = nil
	s.pendingPhone = ""
	s.authMu.Unlock()

	name := verified.Nickname
	if name == "" {
		name = models.MaskAccount(verified.Account)
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      true,
		"account": verified.PublicView(),
		"message": fmt.Sprintf("原生 App 短信登录成功：%s。会话已保存到本机私有文件。", name),
	})
}

func (s *Server) handleImportCookie(w http.ResponseWriter, r *http.Request) {
	var body struct {
		CookieText string `json:"cookieText"`
	}
	if err := decodeBody(r, &body); err != nil {
		writeError(w, http.StatusBadRequest, "请求参数无效")
		return
	}
	cookies := store.ParseCookieString(body.CookieText)
	if len(cookies) == 0 {
		writeError(w, http.StatusBadRequest, "没识别到 Cookie。请粘贴 token=...; JSESSIONID=... 或浏览器导出的 Cookie JSON")
		return
	}
	rawToken := strings.TrimSpace(cookies["token"])
	if rawToken == "" {
		writeError(w, http.StatusBadRequest, "Cookie 中缺少 token，请从 cp.allcpp.cn 重新复制")
		return
	}

	// Enrich with anonymous native device cookie & quoted token format
	profile := s.Store.LoadAppProfile()
	auth := s.newAuthClientFn(profile)
	if err := auth.Bootstrap(r.Context()); err == nil {
		for k, v := range auth.SessionCookies() {
			if strings.HasPrefix(k, "JALKS") {
				if _, exists := cookies[k]; !exists {
					cookies[k] = v
				}
			}
		}
	}
	quoted := cppclient.QuoteToken(rawToken)
	cookies["token"] = quoted

	candidate := models.Credentials{
		Token:     quoted,
		Cookies:   cookies,
		UpdatedAt: float64(time.Now().Unix()),
	}
	verifier := cppclient.NewClient(candidate, profile, s.Transport)
	verified, err := verifier.SyncUser(r.Context())
	if err != nil {
		writeError(w, http.StatusBadRequest, "登录态校验失败："+err.Error()+"。若原生网关不接受网页 Cookie，请改用短信登录")
		return
	}
	if err := s.Store.SaveCredentials(verified); err != nil {
		writeError(w, http.StatusInternalServerError, "保存登录态失败："+err.Error())
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      true,
		"account": verified.PublicView(),
		"message": "Cookie 校验通过并已保存（已按原生 App 协议验证）。",
	})
}

func (s *Server) handleVerifyAccount(w http.ResponseWriter, r *http.Request) {
	creds := s.Store.LoadCredentials()
	if !creds.IsLoggedIn() {
		writeJSON(w, http.StatusOK, map[string]any{
			"ok":      false,
			"account": creds.PublicView(),
			"error":   "当前尚未登录，请先使用原生 App 短信登录或导入 Cookie",
		})
		return
	}
	client := s.newAppClient()
	verified, err := client.SyncUser(r.Context())
	if err != nil {
		writeError(w, http.StatusBadRequest, "登录态校验失败："+err.Error()+"，请重新登录")
		return
	}
	_ = s.Store.SaveCredentials(verified)
	name := verified.Nickname
	if name == "" {
		name = models.MaskAccount(verified.Account)
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      true,
		"account": verified.PublicView(),
		"message": fmt.Sprintf("原生 App 会话有效：%s（UID %d）。", name, verified.UserID),
	})
}

func (s *Server) handleLogout(w http.ResponseWriter, r *http.Request) {
	s.authMu.Lock()
	s.pendingAuth = nil
	s.pendingPhone = ""
	s.authMu.Unlock()

	empty, err := s.Store.ClearCredentials()
	if err != nil {
		writeError(w, http.StatusInternalServerError, "退出登录失败："+err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      true,
		"account": empty.PublicView(),
		"message": "已退出本地登录态。服务器端会话可能需要等待自然过期。",
	})
}

// ---------------------------------------------------------------------------
// Notification handlers
// ---------------------------------------------------------------------------

func (s *Server) handleGetNotifications(w http.ResponseWriter, r *http.Request) {
	cfg := s.Store.LoadNotificationConfig()
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      true,
		"config":  cfg,
		"summary": cfg.ChannelSummary(),
		"remotes": cfg.RemoteNames(),
		"issues":  cfg.ValidationIssues(),
	})
}

func (s *Server) handleSaveNotifications(w http.ResponseWriter, r *http.Request) {
	var cfg notify.Config
	if err := decodeBody(r, &cfg); err != nil {
		writeError(w, http.StatusBadRequest, "通知配置格式无效")
		return
	}
	// Preserve existing timeout/retry tuning if omitted
	existing := s.Store.LoadNotificationConfig()
	if cfg.Retries == 0 {
		cfg.Retries = existing.Retries
	}
	if cfg.BackoffSeconds == 0 {
		cfg.BackoffSeconds = existing.BackoffSeconds
	}
	if cfg.ConnectTimeout == 0 {
		cfg.ConnectTimeout = existing.ConnectTimeout
	}
	if cfg.ReadTimeout == 0 {
		cfg.ReadTimeout = existing.ReadTimeout
	}
	cfg = cfg.Normalized()
	issues := cfg.ValidationIssues()
	if len(issues) > 0 {
		writeJSON(w, http.StatusBadRequest, map[string]any{
			"ok":      false,
			"error":   "配置校验失败：" + strings.Join(issues, "；"),
			"config":  cfg,
			"summary": cfg.ChannelSummary(),
			"remotes": cfg.RemoteNames(),
			"issues":  issues,
		})
		return
	}
	if err := s.Store.SaveNotificationConfig(cfg); err != nil {
		writeError(w, http.StatusInternalServerError, "保存通知配置失败："+err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      true,
		"config":  cfg,
		"summary": cfg.ChannelSummary(),
		"remotes": cfg.RemoteNames(),
		"issues":  issues,
		"message": "通知设置已保存到本机私有文件（权限 0600），将在下次抢票生效。",
	})
}

func (s *Server) handleTestNotifications(w http.ResponseWriter, r *http.Request) {
	var cfg notify.Config
	if err := decodeBody(r, &cfg); err != nil {
		writeError(w, http.StatusBadRequest, "通知配置格式无效")
		return
	}
	existing := s.Store.LoadNotificationConfig()
	if cfg.Retries == 0 {
		cfg.Retries = existing.Retries
	}
	if cfg.BackoffSeconds == 0 {
		cfg.BackoffSeconds = existing.BackoffSeconds
	}
	if cfg.ConnectTimeout == 0 {
		cfg.ConnectTimeout = existing.ConnectTimeout
	}
	if cfg.ReadTimeout == 0 {
		cfg.ReadTimeout = existing.ReadTimeout
	}
	cfg = cfg.Normalized()
	issues := cfg.ValidationIssues()
	if len(issues) > 0 {
		writeJSON(w, http.StatusBadRequest, map[string]any{
			"ok":      false,
			"error":   "配置校验失败：" + strings.Join(issues, "；"),
			"config":  cfg,
			"summary": cfg.ChannelSummary(),
			"remotes": cfg.RemoteNames(),
			"issues":  issues,
		})
		return
	}
	if err := s.Store.SaveNotificationConfig(cfg); err != nil {
		writeError(w, http.StatusInternalServerError, "保存通知配置失败："+err.Error())
		return
	}
	notifier := notify.NewNotifier(cfg, nil)
	if len(notifier.Channels) == 0 {
		writeJSON(w, http.StatusBadRequest, map[string]any{
			"ok":      false,
			"error":   "未启用任何通知渠道（请开启本机通知或填写 ntfy / 其他远程渠道）",
			"config":  cfg,
			"summary": cfg.ChannelSummary(),
			"remotes": cfg.RemoteNames(),
			"issues":  issues,
		})
		return
	}
	results := notifier.Send(r.Context(), "AllCPP 通知测试", "这是一条测试通知，不代表抢票结果。")
	delivered := 0
	var failed []string
	for _, res := range results {
		if res.OK {
			delivered++
		} else {
			failed = append(failed, fmt.Sprintf("%s: %s", res.Channel, res.Error))
		}
	}
	msg := fmt.Sprintf("测试通知已送达（%d/%d 个渠道）。", delivered, len(results))
	if delivered < len(results) {
		msg = fmt.Sprintf("测试通知部分失败（%d/%d 送达）：%s", delivered, len(results), strings.Join(failed, "、"))
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      delivered == len(results),
		"message": msg,
		"results": results,
		"config":  cfg,
		"summary": cfg.ChannelSummary(),
		"remotes": cfg.RemoteNames(),
		"issues":  issues,
	})
}

// ---------------------------------------------------------------------------
// Event, tickets & purchasers
// ---------------------------------------------------------------------------

func (s *Server) handleLoadEvent(w http.ResponseWriter, r *http.Request) {
	var body struct {
		EventInput string `json:"eventInput"`
	}
	if err := decodeBody(r, &body); err != nil {
		writeError(w, http.StatusBadRequest, "请求参数无效")
		return
	}
	eventID, err := models.ParseEventID(body.EventInput)
	if err != nil {
		writeError(w, http.StatusBadRequest, err.Error())
		return
	}

	client := s.newAppClient()
	event, err := client.GetEvent(r.Context(), eventID)
	if err != nil {
		writeError(w, http.StatusBadGateway, "加载活动失败："+err.Error())
		return
	}
	ticketData, rtt, err := client.GetTicketData(r.Context(), eventID)
	if err != nil {
		writeError(w, http.StatusBadGateway, "加载票档失败："+err.Error())
		return
	}
	if event.Name == "" && ticketData.Event.Name != "" {
		event.Name = ticketData.Event.Name
	}

	var purchasers []models.Purchaser
	purchaserInfo := "登录后可读取常用购票人；当前仍可预览活动与票档。"
	loggedIn := client.Credentials().IsLoggedIn()
	if loggedIn {
		list, pErr := client.GetPurchasers(r.Context())
		if pErr != nil {
			purchaserInfo = "读取购票人失败：" + pErr.Error()
		} else {
			purchasers = list
			if len(list) == 0 {
				purchaserInfo = "账号下暂无常用购票人。请先在官方 CPP App「购票人管理」中添加实名信息。"
			} else {
				purchaserInfo = fmt.Sprintf("已读取 %d 位常用购票人，可直接拖入下方各票档右侧框中。", len(list))
			}
		}
	}
	if purchasers == nil {
		purchasers = []models.Purchaser{}
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"ok":            true,
		"event":         event,
		"tickets":       ticketData.Tickets,
		"purchasers":    purchasers,
		"purchaserInfo": purchaserInfo,
		"rttMs":         float64(rtt.Microseconds()) / 1000.0,
	})
}

func (s *Server) handleGetPurchasers(w http.ResponseWriter, r *http.Request) {
	creds := s.Store.LoadCredentials()
	if !creds.IsLoggedIn() {
		writeJSON(w, http.StatusOK, map[string]any{
			"ok":         true,
			"loggedIn":   false,
			"purchasers": []models.Purchaser{},
			"info":       "登录后可读取常用购票人。",
		})
		return
	}
	client := s.newAppClient()
	list, err := client.GetPurchasers(r.Context())
	if err != nil {
		writeError(w, http.StatusBadGateway, "读取购票人失败："+err.Error())
		return
	}
	if list == nil {
		list = []models.Purchaser{}
	}
	info := fmt.Sprintf("已读取 %d 位常用购票人，可直接拖入下方各票档右侧框中。", len(list))
	if len(list) == 0 {
		info = "账号下暂无常用购票人。请先在官方 CPP App「购票人管理」中添加实名信息。"
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":         true,
		"loggedIn":   true,
		"purchasers": list,
		"info":       info,
	})
}

// ---------------------------------------------------------------------------
// Runner start / stop / snapshot / SSE stream
// ---------------------------------------------------------------------------

type startTicketItem struct {
	TicketTypeID   int64   `json:"ticketTypeId"`
	TicketName     string  `json:"ticketName"`
	Quantity       int     `json:"quantity"`
	PurchaserIDs   []int64 `json:"purchaserIds"`
	RealnameAuth   bool    `json:"realnameAuth"`
	Limit          int     `json:"limit"`
	RemainingQuota *int    `json:"remainingQuota"`
}

type startRunRequest struct {
	EventInput         string            `json:"eventInput"`
	EventID            int64             `json:"eventId"`
	EventName          string            `json:"eventName"`
	StartTime          string            `json:"startTime"`
	IntervalMS         int               `json:"intervalMs"`
	DurationMinutes    int               `json:"durationMinutes"`
	WarmupSeconds      int               `json:"warmupSeconds"`
	AdvanceMS          int               `json:"advanceMs"`
	SubmitAtStart      bool              `json:"submitAtStart"`
	BackoffOnRateLimit bool              `json:"backoffOnRateLimit"`
	Items              []startTicketItem `json:"items"`
}

func (s *Server) handleStartRun(w http.ResponseWriter, r *http.Request) {
	if s.Runner.IsRunning() {
		writeError(w, http.StatusConflict, "当前已有抢票任务在运行，请先停止或等待结束")
		return
	}
	creds := s.Store.LoadCredentials()
	if !creds.IsLoggedIn() {
		writeError(w, http.StatusUnauthorized, "请先在首页「账号与通知」中登录 AllCPP 账号")
		return
	}

	var req startRunRequest
	if err := decodeBody(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, "请求参数无效")
		return
	}
	eventID, err := models.ParseEventID(req.EventInput)
	if err != nil {
		writeError(w, http.StatusBadRequest, err.Error())
		return
	}
	if req.EventID > 0 && req.EventID != eventID {
		writeError(w, http.StatusBadRequest, "活动输入框已修改，请先点击「加载活动」刷新票档后再开始")
		return
	}
	if len(req.Items) == 0 {
		writeError(w, http.StatusBadRequest, "请先加载活动并选择至少一个票档")
		return
	}

	cleanStart := strings.TrimSpace(req.StartTime)
	if cleanStart != "" {
		if _, err := models.ParseStartTime(cleanStart); err != nil {
			writeError(w, http.StatusBadRequest, err.Error())
			return
		}
	}

	configs := make([]models.RunConfig, 0, len(req.Items))
	ticketIDs := make([]int64, 0, len(req.Items))
	for _, item := range req.Items {
		if item.TicketTypeID <= 0 {
			writeError(w, http.StatusBadRequest, "所选票档信息无效，请重新加载活动")
			return
		}
		name := item.TicketName
		if name == "" {
			name = fmt.Sprintf("%d", item.TicketTypeID)
		}
		limit := item.Limit
		if limit <= 0 || limit > 4 {
			limit = 4
		}
		if item.Quantity < 1 || item.Quantity > limit {
			writeError(w, http.StatusBadRequest, fmt.Sprintf("票档「%s」购买数量需在 1–%d 张之间", name, limit))
			return
		}
		if item.RemainingQuota != nil && *item.RemainingQuota < item.Quantity {
			writeError(w, http.StatusBadRequest, fmt.Sprintf("票档「%s」剩余限购额度仅剩 %d 张", name, *item.RemainingQuota))
			return
		}
		pids := make([]int64, 0, len(item.PurchaserIDs))
		seen := map[int64]struct{}{}
		for _, pid := range item.PurchaserIDs {
			if pid > 0 {
				if _, ok := seen[pid]; !ok {
					seen[pid] = struct{}{}
					pids = append(pids, pid)
				}
			}
		}
		if item.RealnameAuth && len(pids) != item.Quantity {
			writeError(w, http.StatusBadRequest, fmt.Sprintf("票档「%s」需要实名购票人，请在右侧框中拖入恰好 %d 位购票人（当前 %d 位）", name, item.Quantity, len(pids)))
			return
		}
		if len(pids) > item.Quantity {
			writeError(w, http.StatusBadRequest, fmt.Sprintf("票档「%s」拖入的购票人数量不能多于购买数量", name))
			return
		}

		cfg := models.RunConfig{
			EventID:            eventID,
			TicketTypeID:       item.TicketTypeID,
			TicketName:         name,
			EventName:          req.EventName,
			Count:              item.Quantity,
			PurchaserIDs:       pids,
			StartTime:          cleanStart,
			IntervalMS:         req.IntervalMS,
			DurationMinutes:    req.DurationMinutes,
			WarmupSeconds:      req.WarmupSeconds,
			AdvanceMS:          req.AdvanceMS,
			SubmitAtStart:      req.SubmitAtStart,
			BackoffOnRateLimit: req.BackoffOnRateLimit,
		}.Normalized()
		configs = append(configs, cfg)
		ticketIDs = append(ticketIDs, cfg.TicketTypeID)
	}

	if err := s.Runner.StartMany(configs, s.clientFactory); err != nil {
		writeError(w, http.StatusConflict, "启动失败："+err.Error())
		return
	}

	_ = s.Store.SaveSettings(map[string]any{
		"event":                 strings.TrimSpace(req.EventInput),
		"ticket_ids":            ticketIDs,
		"quantity":              configs[0].Count,
		"start_time":            cleanStart,
		"interval_ms":           configs[0].IntervalMS,
		"duration_minutes":      configs[0].DurationMinutes,
		"warmup_seconds":        configs[0].WarmupSeconds,
		"advance_ms":            configs[0].AdvanceMS,
		"submit_at_start":       configs[0].SubmitAtStart,
		"backoff_on_rate_limit": configs[0].BackoffOnRateLimit,
	})

	countLabel := ""
	if len(configs) > 1 {
		countLabel = fmt.Sprintf("（并发 %d 个票档）", len(configs))
	}
	targetText := "；立即开始"
	if cleanStart != "" {
		targetText = "；计划开售时间 " + cleanStart
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      true,
		"message": fmt.Sprintf("已启动抢票%s%s。请保持程序运行，成功后请立即在官方 App 付款。", countLabel, targetText),
		"run":     s.Runner.Snapshot(),
	})
}

func (s *Server) handleStopRun(w http.ResponseWriter, r *http.Request) {
	if s.Runner.Stop() {
		writeJSON(w, http.StatusOK, map[string]any{
			"ok":      true,
			"message": "已发送停止请求。若下单请求已经发出，程序会等待该请求返回。",
			"run":     s.Runner.Snapshot(),
		})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":      true,
		"message": "当前没有正在运行的抢票任务。",
		"run":     s.Runner.Snapshot(),
	})
}

func (s *Server) handleRunSnapshot(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":  true,
		"run": s.Runner.Snapshot(),
	})
}

func (s *Server) handleRunStream(w http.ResponseWriter, r *http.Request) {
	flusher, ok := w.(http.Flusher)
	if !ok {
		writeError(w, http.StatusInternalServerError, "Streaming unsupported")
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("Connection", "keep-alive")
	w.Header().Set("X-Accel-Buffering", "no")

	sendSnap := func(snap runner.Snapshot) error {
		b, err := json.Marshal(snap)
		if err != nil {
			return err
		}
		if _, err := fmt.Fprintf(w, "data: %s\n\n", b); err != nil {
			return err
		}
		flusher.Flush()
		return nil
	}

	ch := s.Runner.Subscribe()
	defer s.Runner.Unsubscribe(ch)

	// Send initial snapshot immediately
	if err := sendSnap(s.Runner.Snapshot()); err != nil {
		return
	}

	heartbeat := time.NewTicker(15 * time.Second)
	defer heartbeat.Stop()

	for {
		select {
		case <-r.Context().Done():
			return
		case snap := <-ch:
			if err := sendSnap(snap); err != nil {
				return
			}
		case <-heartbeat.C:
			if _, err := fmt.Fprint(w, ": ping\n\n"); err != nil {
				return
			}
			flusher.Flush()
		}
	}
}

// ListenAndServe starts the HTTP server with graceful context cancellation.
func ListenAndServe(ctx context.Context, addr string, handler http.Handler) error {
	ln, err := net.Listen("tcp", addr)
	if err != nil {
		return err
	}
	return Serve(ctx, ln, handler)
}

// Serve serves HTTP requests on an existing listener and exits cleanly when ctx is cancelled,
// immediately cancelling active SSE streams via BaseContext.
func Serve(ctx context.Context, ln net.Listener, handler http.Handler) error {
	httpSrv := &http.Server{
		Handler:           handler,
		ReadHeaderTimeout: 10 * time.Second,
		BaseContext: func(net.Listener) context.Context {
			return ctx
		},
	}
	errCh := make(chan error, 1)
	go func() {
		if err := httpSrv.Serve(ln); err != nil && !errors.Is(err, http.ErrServerClosed) {
			errCh <- err
		}
		close(errCh)
	}()

	select {
	case <-ctx.Done():
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		if err := httpSrv.Shutdown(shutdownCtx); err != nil {
			if errors.Is(err, context.DeadlineExceeded) {
				_ = httpSrv.Close()
				return nil
			}
			return err
		}
		return nil
	case err := <-errCh:
		return err
	}
}
