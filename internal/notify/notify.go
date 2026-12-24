package notify

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"html"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"runtime"
	"slices"
	"strings"
	"time"

	"github.com/eeetechen/cpp-ticket/internal/models"
)

var (
	AllEvents     = []string{"success", "uncertain", "blocked", "failed", "stopped"}
	DefaultEvents = []string{"success", "uncertain", "blocked"}

	channelLabels = map[string]string{
		"local":           "本机通知",
		"Bark":            "Bark",
		"ServerChanTurbo": "Server酱 Turbo",
		"PushPlus":        "PushPlus",
		"Ntfy":            "ntfy",
		"Telegram":        "Telegram",
	}
)

// Config holds user notification preferences (compatible with ~/.cpp-ticket/notifications.json).
type Config struct {
	LocalEnabled      bool     `json:"local_enabled"`
	Sound             bool     `json:"sound"`
	Events            []string `json:"events"`
	BarkToken         string   `json:"bark_token"`
	ServerChanKey     string   `json:"serverchan_key"`
	PushPlusToken     string   `json:"pushplus_token"`
	NtfyURL           string   `json:"ntfy_url"`
	NtfyUsername      string   `json:"ntfy_username"`
	NtfyPassword      string   `json:"ntfy_password"`
	TelegramBotToken  string   `json:"telegram_bot_token"`
	TelegramChatID    string   `json:"telegram_chat_id"`
	TelegramHTTPProxy string   `json:"telegram_http_proxy"`
	Retries           int      `json:"retries"`
	BackoffSeconds    float64  `json:"backoff_seconds"`
	ConnectTimeout    float64  `json:"connect_timeout"`
	ReadTimeout       float64  `json:"read_timeout"`
}

func DefaultConfig() Config {
	return Config{
		LocalEnabled:   true,
		Sound:          true,
		Events:         slices.Clone(DefaultEvents),
		Retries:        3,
		BackoffSeconds: 0.5,
		ConnectTimeout: 3.0,
		ReadTimeout:    5.0,
	}
}

func ConfigFromMap(data map[string]any) Config {
	cfg := DefaultConfig()
	if data == nil {
		return cfg
	}
	if v, ok := data["local_enabled"]; ok {
		cfg.LocalEnabled = models.AsBool(v)
	}
	if v, ok := data["sound"]; ok {
		cfg.Sound = models.AsBool(v)
	}
	if v, ok := data["events"]; ok {
		cfg.Events = parseEvents(v)
	}
	cfg.BarkToken = strings.TrimSpace(models.AsString(data["bark_token"]))
	cfg.ServerChanKey = strings.TrimSpace(models.AsString(data["serverchan_key"]))
	cfg.PushPlusToken = strings.TrimSpace(models.AsString(data["pushplus_token"]))
	cfg.NtfyURL = strings.TrimSpace(models.AsString(data["ntfy_url"]))
	cfg.NtfyUsername = strings.TrimSpace(models.AsString(data["ntfy_username"]))
	cfg.NtfyPassword = strings.TrimSpace(models.AsString(data["ntfy_password"]))
	cfg.TelegramBotToken = strings.TrimSpace(models.AsString(data["telegram_bot_token"]))
	cfg.TelegramChatID = strings.TrimSpace(models.AsString(data["telegram_chat_id"]))
	cfg.TelegramHTTPProxy = strings.TrimSpace(models.AsString(data["telegram_http_proxy"]))
	if v, ok := data["retries"]; ok {
		cfg.Retries = int(models.AsInt64(v))
	}
	if f, ok := data["backoff_seconds"].(float64); ok {
		cfg.BackoffSeconds = f
	}
	if f, ok := data["connect_timeout"].(float64); ok {
		cfg.ConnectTimeout = f
	}
	if f, ok := data["read_timeout"].(float64); ok {
		cfg.ReadTimeout = f
	}
	return cfg.Normalized()
}

func parseEvents(raw any) []string {
	if raw == nil {
		return slices.Clone(DefaultEvents)
	}
	var items []string
	switch v := raw.(type) {
	case string:
		for _, part := range strings.Split(strings.ReplaceAll(v, "，", ","), ",") {
			items = append(items, part)
		}
	case []string:
		items = v
	case []any:
		for _, el := range v {
			items = append(items, models.AsString(el))
		}
	default:
		return slices.Clone(DefaultEvents)
	}
	out := make([]string, 0, len(items))
	for _, it := range items {
		name := strings.ToLower(strings.TrimSpace(it))
		if slices.Contains(AllEvents, name) && !slices.Contains(out, name) {
			out = append(out, name)
		}
	}
	return out
}

func (c Config) Normalized() Config {
	out := c
	if out.Events == nil {
		out.Events = slices.Clone(DefaultEvents)
	} else {
		out.Events = parseEvents(out.Events)
	}
	out.BarkToken = strings.TrimSpace(out.BarkToken)
	out.ServerChanKey = strings.TrimSpace(out.ServerChanKey)
	out.PushPlusToken = strings.TrimSpace(out.PushPlusToken)
	out.NtfyURL = strings.TrimSpace(out.NtfyURL)
	out.NtfyUsername = strings.TrimSpace(out.NtfyUsername)
	out.NtfyPassword = strings.TrimSpace(out.NtfyPassword)
	out.TelegramBotToken = strings.TrimSpace(out.TelegramBotToken)
	out.TelegramChatID = strings.TrimSpace(out.TelegramChatID)
	out.TelegramHTTPProxy = strings.TrimSpace(out.TelegramHTTPProxy)
	if out.Retries < 1 {
		out.Retries = 3
	}
	if out.Retries > 10 {
		out.Retries = 10
	}
	if out.BackoffSeconds < 0 {
		out.BackoffSeconds = 0
	}
	if out.BackoffSeconds > 10 {
		out.BackoffSeconds = 10
	}
	if out.ConnectTimeout < 0.5 {
		out.ConnectTimeout = 3.0
	}
	if out.ConnectTimeout > 30 {
		out.ConnectTimeout = 30
	}
	if out.ReadTimeout < 0.5 {
		out.ReadTimeout = 5.0
	}
	if out.ReadTimeout > 60 {
		out.ReadTimeout = 60
	}
	return out
}

func (c Config) ToStorageMap() map[string]any {
	n := c.Normalized()
	return map[string]any{
		"schema":              "cpp-ticket/notifications",
		"version":             1,
		"local_enabled":       n.LocalEnabled,
		"sound":               n.Sound,
		"events":              n.Events,
		"bark_token":          n.BarkToken,
		"serverchan_key":      n.ServerChanKey,
		"pushplus_token":      n.PushPlusToken,
		"ntfy_url":            n.NtfyURL,
		"ntfy_username":       n.NtfyUsername,
		"ntfy_password":       n.NtfyPassword,
		"telegram_bot_token":  n.TelegramBotToken,
		"telegram_chat_id":    n.TelegramChatID,
		"telegram_http_proxy": n.TelegramHTTPProxy,
		"retries":             n.Retries,
		"backoff_seconds":     n.BackoffSeconds,
		"connect_timeout":     n.ConnectTimeout,
		"read_timeout":        n.ReadTimeout,
	}
}

func (c Config) ChannelNames() []string {
	var names []string
	if c.LocalEnabled {
		names = append(names, "local")
	}
	if c.BarkToken != "" {
		names = append(names, "Bark")
	}
	if c.ServerChanKey != "" {
		names = append(names, "ServerChanTurbo")
	}
	if c.PushPlusToken != "" {
		names = append(names, "PushPlus")
	}
	if c.NtfyURL != "" {
		names = append(names, "Ntfy")
	}
	if c.TelegramBotToken != "" && c.TelegramChatID != "" {
		names = append(names, "Telegram")
	}
	return names
}

func (c Config) ChannelSummary() string {
	names := c.ChannelNames()
	if len(names) == 0 {
		return "未配置"
	}
	labels := make([]string, 0, len(names))
	for _, n := range names {
		if n == "local" {
			if c.Sound {
				labels = append(labels, "本机通知（声音开）")
			} else {
				labels = append(labels, "本机通知（静音）")
			}
			continue
		}
		if lbl, ok := channelLabels[n]; ok {
			labels = append(labels, lbl)
		} else {
			labels = append(labels, n)
		}
	}
	return strings.Join(labels, "、")
}

func (c Config) RemoteNames() []string {
	var out []string
	for _, n := range c.ChannelNames() {
		if n == "local" {
			continue
		}
		if lbl, ok := channelLabels[n]; ok {
			out = append(out, lbl)
		} else {
			out = append(out, n)
		}
	}
	return out
}

func (c Config) ValidationIssues() []string {
	var issues []string
	if (c.TelegramBotToken != "") != (c.TelegramChatID != "") {
		issues = append(issues, "Telegram 需要同时配置 bot token 与 chat_id")
	}
	if c.NtfyURL != "" {
		u, err := url.Parse(c.NtfyURL)
		if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
			issues = append(issues, "ntfy URL 必须是完整的 http(s) 地址")
		}
	}
	if strings.HasPrefix(strings.ToLower(c.BarkToken), "http://") || strings.HasPrefix(strings.ToLower(c.BarkToken), "https://") {
		u, err := url.Parse(c.BarkToken)
		if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
			issues = append(issues, "Bark 自建地址无效")
		}
	} else if c.BarkToken != "" && strings.ContainsAny(c.BarkToken, "/?#\r\n ") {
		issues = append(issues, "Bark key 格式无效（如需自建服务器请填完整 http(s) 地址）")
	}
	if c.TelegramHTTPProxy != "" {
		u, err := url.Parse(c.TelegramHTTPProxy)
		if err != nil || !slices.Contains([]string{"http", "https", "socks5", "socks5h"}, u.Scheme) {
			issues = append(issues, "Telegram 代理 URL 格式无效")
		}
	}
	return issues
}

// Channel sends a generic title + body notification.
type Channel interface {
	ID() string
	DisplayName() string
	Send(ctx context.Context, title, body string) error
}

type Result struct {
	Channel  string `json:"channel"`
	OK       bool   `json:"ok"`
	Attempts int    `json:"attempts"`
	Error    string `json:"error,omitempty"`
}

// ProviderError represents a safe, non-secret provider rejection message.
type ProviderError struct {
	Msg string
}

func (e ProviderError) Error() string { return e.Msg }

func safeError(err error) string {
	if err == nil {
		return ""
	}
	var pe ProviderError
	if errors.As(err, &pe) {
		return pe.Msg
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return "Timeout"
	}
	var ne net.Error
	if errors.As(err, &ne) && ne.Timeout() {
		return "Timeout"
	}
	return "Network error"
}

func newHTTPClient(connectSec, readSec float64, proxyURL string) *http.Client {
	transport := &http.Transport{
		DialContext: (&net.Dialer{
			Timeout: time.Duration(connectSec * float64(time.Second)),
		}).DialContext,
		TLSHandshakeTimeout:   time.Duration(connectSec * float64(time.Second)),
		ResponseHeaderTimeout: time.Duration(readSec * float64(time.Second)),
	}
	if proxyURL != "" {
		if u, err := url.Parse(proxyURL); err == nil {
			transport.Proxy = http.ProxyURL(u)
		}
	}
	return &http.Client{
		Transport: transport,
		Timeout:   time.Duration((connectSec + readSec) * float64(time.Second)),
	}
}

// LocalChannel uses macOS osascript notification or terminal bell fallback.
type LocalChannel struct {
	Sound bool
}

func (c LocalChannel) ID() string          { return "local" }
func (c LocalChannel) DisplayName() string { return "本机通知" }

func appleScriptQuote(text string) string {
	cleaned := strings.Map(func(r rune) rune {
		if r == '\r' || r == '\n' || r == 0 {
			return -1
		}
		return r
	}, text)
	cleaned = strings.ReplaceAll(cleaned, `\`, `\\`)
	cleaned = strings.ReplaceAll(cleaned, `"`, `\"`)
	return `"` + cleaned + `"`
}

func (c LocalChannel) Send(ctx context.Context, title, body string) error {
	if runtime.GOOS != "darwin" {
		_, _ = os.Stderr.WriteString("\a")
		return nil
	}
	osaPath, err := exec.LookPath("osascript")
	if err != nil {
		_, _ = os.Stderr.WriteString("\a")
		return nil
	}
	script := fmt.Sprintf("display notification %s with title %s", appleScriptQuote(body), appleScriptQuote(title))
	if c.Sound {
		script += ` sound name "Glass"`
	}
	cmdCtx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	cmd := exec.CommandContext(cmdCtx, osaPath, "-e", script)
	if err := cmd.Run(); err != nil {
		return ProviderError{Msg: "osascript failed"}
	}
	return nil
}

// NtfyChannel sends notifications to an ntfy topic URL with optional Basic Auth.
type NtfyChannel struct {
	URL      string
	Username string
	Password string
	Client   *http.Client
}

func (c NtfyChannel) ID() string          { return "Ntfy" }
func (c NtfyChannel) DisplayName() string { return "ntfy" }

func (c NtfyChannel) Send(ctx context.Context, title, body string) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.URL, strings.NewReader(body))
	if err != nil {
		return err
	}
	encodedTitle := base64.StdEncoding.EncodeToString([]byte(title))
	req.Header.Set("Title", "=?UTF-8?B?"+encodedTitle+"?=")
	req.Header.Set("Priority", "5")
	req.Header.Set("Tags", "rotating_light")
	if c.Username != "" || c.Password != "" {
		raw := base64.StdEncoding.EncodeToString([]byte(c.Username + ":" + c.Password))
		req.Header.Set("Authorization", "Basic "+raw)
	}
	resp, err := c.Client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
	if resp.StatusCode >= 400 {
		return ProviderError{Msg: fmt.Sprintf("HTTP %d", resp.StatusCode)}
	}
	return nil
}

// BarkChannel sends push notifications via Bark.
type BarkChannel struct {
	Token  string
	Client *http.Client
}

func (c BarkChannel) ID() string          { return "Bark" }
func (c BarkChannel) DisplayName() string { return "Bark" }

func (c BarkChannel) Send(ctx context.Context, title, body string) error {
	base := strings.TrimRight(c.Token, "/")
	low := strings.ToLower(base)
	if !strings.HasPrefix(low, "http://") && !strings.HasPrefix(low, "https://") {
		base = "https://api.day.app/" + url.PathEscape(base)
	}
	endpoint := fmt.Sprintf("%s/%s/%s", base, url.PathEscape(title), url.PathEscape(body))
	payload, _ := json.Marshal(map[string]any{
		"group":  "cpp-ticket",
		"sound":  "telegraph",
		"level":  "critical",
		"volume": 10,
	})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(payload))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.Client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
	if resp.StatusCode >= 400 {
		return ProviderError{Msg: fmt.Sprintf("HTTP %d", resp.StatusCode)}
	}
	var parsed map[string]any
	if json.Unmarshal(raw, &parsed) == nil {
		if code, ok := parsed["code"]; ok && code != nil && models.AsInt64(code) != 200 {
			return ProviderError{Msg: fmt.Sprintf("Bark 返回错误码 %v", code)}
		}
	}
	return nil
}

// ServerChanChannel sends notifications via ServerChan Turbo.
type ServerChanChannel struct {
	Key    string
	Client *http.Client
}

func (c ServerChanChannel) ID() string          { return "ServerChanTurbo" }
func (c ServerChanChannel) DisplayName() string { return "Server酱 Turbo" }

func (c ServerChanChannel) Send(ctx context.Context, title, body string) error {
	endpoint := fmt.Sprintf("https://sctapi.ftqq.com/%s.send", url.PathEscape(c.Key))
	payload, _ := json.Marshal(map[string]string{"title": title, "desp": body})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(payload))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.Client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
	if resp.StatusCode >= 400 {
		return ProviderError{Msg: fmt.Sprintf("HTTP %d", resp.StatusCode)}
	}
	var parsed map[string]any
	if json.Unmarshal(raw, &parsed) == nil {
		if code, ok := parsed["code"]; ok && code != nil && models.AsInt64(code) != 0 {
			return ProviderError{Msg: fmt.Sprintf("Server酱返回错误码 %v", code)}
		}
	}
	return nil
}

// PushPlusChannel sends notifications via PushPlus.
type PushPlusChannel struct {
	Token  string
	Client *http.Client
}

func (c PushPlusChannel) ID() string          { return "PushPlus" }
func (c PushPlusChannel) DisplayName() string { return "PushPlus" }

func (c PushPlusChannel) Send(ctx context.Context, title, body string) error {
	payload, _ := json.Marshal(map[string]string{
		"token":    c.Token,
		"title":    title,
		"content":  body,
		"template": "txt",
	})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, "https://www.pushplus.plus/send", bytes.NewReader(payload))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.Client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
	if resp.StatusCode >= 400 {
		return ProviderError{Msg: fmt.Sprintf("HTTP %d", resp.StatusCode)}
	}
	var parsed map[string]any
	if json.Unmarshal(raw, &parsed) == nil {
		if code, ok := parsed["code"]; ok && code != nil && models.AsInt64(code) != 200 {
			return ProviderError{Msg: fmt.Sprintf("PushPlus 返回错误码 %v", code)}
		}
	}
	return nil
}

// TelegramChannel sends HTML notifications via Telegram Bot API.
type TelegramChannel struct {
	BotToken string
	ChatID   string
	Client   *http.Client
}

func (c TelegramChannel) ID() string          { return "Telegram" }
func (c TelegramChannel) DisplayName() string { return "Telegram" }

func (c TelegramChannel) Send(ctx context.Context, title, body string) error {
	endpoint := fmt.Sprintf("https://api.telegram.org/bot%s/sendMessage", c.BotToken)
	text := fmt.Sprintf("<b>%s</b>\n\n%s", html.EscapeString(title), html.EscapeString(body))
	payload, _ := json.Marshal(map[string]string{
		"chat_id":    c.ChatID,
		"text":       text,
		"parse_mode": "HTML",
	})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(payload))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.Client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
	if resp.StatusCode >= 400 {
		return ProviderError{Msg: fmt.Sprintf("HTTP %d", resp.StatusCode)}
	}
	var parsed map[string]any
	if json.Unmarshal(raw, &parsed) == nil {
		if okVal, exists := parsed["ok"]; exists && !models.AsBool(okVal) {
			return ProviderError{Msg: "Telegram 返回 ok=false"}
		}
	}
	return nil
}

// BuildChannels instantiates all configured and valid channels.
func BuildChannels(cfg Config) []Channel {
	n := cfg.Normalized()
	httpClient := newHTTPClient(n.ConnectTimeout, n.ReadTimeout, "")
	var channels []Channel
	if n.LocalEnabled {
		channels = append(channels, LocalChannel{Sound: n.Sound})
	}
	if n.BarkToken != "" {
		channels = append(channels, BarkChannel{Token: n.BarkToken, Client: httpClient})
	}
	if n.ServerChanKey != "" {
		channels = append(channels, ServerChanChannel{Key: n.ServerChanKey, Client: httpClient})
	}
	if n.PushPlusToken != "" {
		channels = append(channels, PushPlusChannel{Token: n.PushPlusToken, Client: httpClient})
	}
	if n.NtfyURL != "" {
		hasNtfyErr := false
		for _, issue := range n.ValidationIssues() {
			if strings.HasPrefix(issue, "ntfy URL") {
				hasNtfyErr = true
				break
			}
		}
		if !hasNtfyErr {
			channels = append(channels, NtfyChannel{
				URL:      n.NtfyURL,
				Username: n.NtfyUsername,
				Password: n.NtfyPassword,
				Client:   httpClient,
			})
		}
	}
	if n.TelegramBotToken != "" && n.TelegramChatID != "" {
		tgClient := httpClient
		if n.TelegramHTTPProxy != "" {
			tgClient = newHTTPClient(n.ConnectTimeout, n.ReadTimeout, n.TelegramHTTPProxy)
		}
		channels = append(channels, TelegramChannel{
			BotToken: n.TelegramBotToken,
			ChatID:   n.TelegramChatID,
			Client:   tgClient,
		})
	}
	return channels
}

// NotificationMessage returns generic, PII-free text for each run outcome.
func NotificationMessage(state string) (string, string) {
	switch state {
	case "success":
		return "AllCPP 抢票成功", "原生 App 已返回下单成功。请立即打开官方 CPP App → 我的票单 → 待付款 完成支付。"
	case "uncertain":
		return "AllCPP 订单结果不确定", "下单请求结果无法确认。请立即打开官方 CPP App → 我的票单 → 待付款 核实；不要重复下单。"
	case "blocked":
		return "AllCPP 需要人工处理", "平台要求答题或人机校验。请打开官方 CPP App 手动处理，本工具不会绕过验证。"
	case "stopped":
		return "AllCPP 已停止", "本次运行已停止。若最后阶段已提交过订单，请到官方 CPP App 待付款核实。"
	default:
		return "AllCPP 本次运行未成功", "程序已结束。请查看电脑上的本机日志，并到官方 CPP App 待付款核对；不要盲目重复提交订单。"
	}
}

type Notifier struct {
	Config   Config
	Channels []Channel
	Log      func(string)
	Sleep    func(time.Duration)
}

func NewNotifier(cfg Config, logFn func(string)) *Notifier {
	n := cfg.Normalized()
	if logFn == nil {
		logFn = func(string) {}
	}
	return &Notifier{
		Config:   n,
		Channels: BuildChannels(n),
		Log:      logFn,
		Sleep:    time.Sleep,
	}
}

func (n *Notifier) NotifyState(ctx context.Context, state string) []Result {
	if !slices.Contains(n.Config.Events, state) {
		return nil
	}
	title, body := NotificationMessage(state)
	return n.Send(ctx, title, body)
}

func (n *Notifier) Send(ctx context.Context, title, body string) []Result {
	if len(n.Channels) == 0 {
		n.Log("[通知] 未配置可用通知渠道；本机通知已关闭且没有远程渠道")
		return nil
	}
	limit := n.Config.Retries
	if limit < 1 {
		limit = 1
	}
	results := make([]Result, 0, len(n.Channels))
	for _, ch := range n.Channels {
		var lastErr string
		delivered := false
		attempts := 0
		for attempt := 1; attempt <= limit; attempt++ {
			attempts = attempt
			if err := ch.Send(ctx, title, body); err != nil {
				lastErr = safeError(err)
				if attempt < limit {
					waitSec := n.Config.BackoffSeconds * float64(int(1)<<(attempt-1))
					n.Log(fmt.Sprintf("[通知] %s 第 %d/%d 次发送失败（%s），%g 秒后重试", ch.DisplayName(), attempt, limit, lastErr, waitSec))
					if waitSec > 0 && n.Sleep != nil {
						n.Sleep(time.Duration(waitSec * float64(time.Second)))
					}
				}
				continue
			}
			delivered = true
			break
		}
		if delivered {
			n.Log(fmt.Sprintf("[通知] %s 发送成功（第 %d/%d 次）", ch.DisplayName(), attempts, limit))
		} else {
			if lastErr == "" {
				lastErr = "未知错误"
			}
			n.Log(fmt.Sprintf("[通知] %s 发送失败（%s），不影响下单结果", ch.DisplayName(), lastErr))
		}
		errMsg := ""
		if !delivered {
			errMsg = lastErr
		}
		results = append(results, Result{
			Channel:  ch.ID(),
			OK:       delivered,
			Attempts: attempts,
			Error:    errMsg,
		})
	}
	return results
}
