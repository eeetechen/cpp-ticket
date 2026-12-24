package cppclient

import (
	"bytes"
	"compress/flate"
	"compress/gzip"
	"compress/zlib"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"net/http/httptrace"
	"net/url"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/andybalholm/brotli"

	"github.com/eeetechen/cpp-ticket/internal/models"
	"github.com/eeetechen/cpp-ticket/internal/protocol"
)

var (
	htmlPrefixes = []string{"<!doctype", "<html", "<head", "<body", "<?xml"}
	scriptRE     = regexp.MustCompile(`(?is)<script[^>]*>.*?</script>|<style[^>]*>.*?</style>`)
	tagRE        = regexp.MustCompile(`(?s)<[^>]+>`)
	wsRE         = regexp.MustCompile(`\s+`)
)

// Client talks to AllCPP using the native iOS App protocol with persistent keep-alive connections.
type Client struct {
	mu          sync.RWMutex
	credentials models.Credentials
	profile     protocol.AppDeviceProfile
	webBase     string
	userBase    string
	httpClient  *http.Client

	clockMu      sync.RWMutex
	serverOffset time.Duration
	httpOffset   time.Duration
	timeSource   string
	lastNTPRTT   time.Duration
}

// NewSharedTransport returns a high-throughput keep-alive HTTP transport tuned for low-latency ticket drops.
func NewSharedTransport() *http.Transport {
	return &http.Transport{
		Proxy: http.ProxyFromEnvironment,
		DialContext: (&net.Dialer{
			Timeout:   protocol.DefaultDialTimeout,
			KeepAlive: 30 * time.Second,
		}).DialContext,
		ForceAttemptHTTP2:     false, // Match native iOS HTTP/1.1 keep-alive behavior on AllCPP gateway
		MaxIdleConns:          32,
		MaxIdleConnsPerHost:   16,
		IdleConnTimeout:       90 * time.Second,
		TLSHandshakeTimeout:   protocol.DefaultDialTimeout,
		ExpectContinueTimeout: 1 * time.Second,
		DisableCompression:    true, // We set Accept-Encoding: gzip, deflate, br and decode explicitly
	}
}

func NewClient(creds models.Credentials, profile protocol.AppDeviceProfile, transport *http.Transport) *Client {
	if transport == nil {
		transport = NewSharedTransport()
	}
	return &Client{
		credentials: creds,
		profile:     profile.Normalized(),
		webBase:     protocol.WebBase,
		userBase:    protocol.UserBase,
		timeSource:  "local",
		httpClient: &http.Client{
			Transport: transport,
			Timeout:   protocol.DefaultHTTPTimeout,
		},
	}
}

// SetBases overrides API base URLs (used in tests).
func (c *Client) SetBases(webBase, userBase string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if webBase != "" {
		c.webBase = strings.TrimRight(webBase, "/")
	}
	if userBase != "" {
		c.userBase = strings.TrimRight(userBase, "/")
	}
}

func (c *Client) Credentials() models.Credentials {
	c.mu.RLock()
	defer c.mu.RUnlock()
	return c.credentials
}

func (c *Client) SetCredentials(creds models.Credentials) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.credentials = creds
}

// Now returns the calibrated wall clock adjusted by SNTP (or coarse HTTP Date fallback).
func (c *Client) Now() time.Time {
	c.clockMu.RLock()
	off := c.serverOffset
	c.clockMu.RUnlock()
	return time.Now().Add(off)
}

func (c *Client) ClockInfo() (source string, offset time.Duration, ntpRTT time.Duration) {
	c.clockMu.RLock()
	defer c.clockMu.RUnlock()
	return c.timeSource, c.serverOffset, c.lastNTPRTT
}

// SyncTime performs multi-sample SNTP clock calibration. When force is true,
// it re-samples even if an earlier NTP sync ran (eliminating long-wait drift).
func (c *Client) SyncTime(force bool) string {
	c.clockMu.RLock()
	curSource := c.timeSource
	c.clockMu.RUnlock()
	if !force && curSource == "ntp" {
		return "ntp"
	}
	sample, err := QueryNTPMultiSample(nil, 3, 800*time.Millisecond)
	if err != nil {
		c.clockMu.RLock()
		defer c.clockMu.RUnlock()
		return c.timeSource
	}
	c.clockMu.Lock()
	c.serverOffset = sample.Offset
	c.timeSource = "ntp"
	c.lastNTPRTT = sample.RTT
	c.clockMu.Unlock()
	return "ntp"
}

func (c *Client) syncHTTPDate(resp *http.Response) {
	dateHeader := resp.Header.Get("Date")
	if dateHeader == "" {
		return
	}
	parsed, err := http.ParseTime(dateHeader)
	if err != nil {
		return
	}
	off := time.Until(parsed)
	c.clockMu.Lock()
	defer c.clockMu.Unlock()
	c.httpOffset = off
	if c.timeSource != "ntp" {
		if math.Abs(off.Seconds()) >= 1.5 {
			c.serverOffset = off
			c.timeSource = "http"
		} else {
			c.serverOffset = 0
			c.timeSource = "local"
		}
	}
}

func formatCookieHeader(cookies map[string]string) string {
	if len(cookies) == 0 {
		return ""
	}
	keys := make([]string, 0, len(cookies))
	for k := range cookies {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	parts := make([]string, 0, len(keys))
	for _, k := range keys {
		v := cookies[k]
		if k == "" || v == "" || strings.ContainsAny(k+v, "\r\n\x00") {
			continue
		}
		parts = append(parts, k+"="+v)
	}
	return strings.Join(parts, "; ")
}

type sendResult struct {
	resp *http.Response
	body []byte
	rtt  time.Duration
}

func (c *Client) send(
	ctx context.Context,
	method string,
	rawURL string,
	query url.Values,
	jsonBody any,
	includeAuth bool,
	uncertainAfterWrite bool,
) (sendResult, error) {
	u, err := url.Parse(rawURL)
	if err != nil {
		return sendResult{}, newErr(ErrKindNetwork, "请求地址无效")
	}
	if len(query) > 0 {
		q := u.Query()
		for k, vals := range query {
			for _, v := range vals {
				q.Set(k, v)
			}
		}
		u.RawQuery = q.Encode()
	}

	var bodyBytes []byte
	contentType := ""
	if jsonBody != nil {
		bodyBytes, err = json.Marshal(jsonBody)
		if err != nil {
			return sendResult{}, newErr(ErrKindProtocol, "序列化请求体失败")
		}
		contentType = protocol.AppJSONContentType
	}

	// Track whether request bytes were actually written to the wire so we never
	// treat a pre-send dial/TLS failure as uncertain, while ALWAYS marking a
	// post-send read timeout/drop as uncertain to prevent duplicate orders.
	wroteRequest := false
	trace := &httptrace.ClientTrace{
		WroteRequest: func(info httptrace.WroteRequestInfo) {
			if info.Err == nil {
				wroteRequest = true
			}
		},
	}
	reqCtx := httptrace.WithClientTrace(ctx, trace)
	var bodyReader io.Reader
	if bodyBytes != nil {
		bodyReader = bytes.NewReader(bodyBytes)
	}
	req, err := http.NewRequestWithContext(reqCtx, method, u.String(), bodyReader)
	if err != nil {
		return sendResult{}, newErr(ErrKindNetwork, "创建网络请求失败")
	}

	c.mu.RLock()
	profile := c.profile
	creds := c.credentials
	c.mu.RUnlock()

	profile.ApplyHeaders(req.Header, contentType)
	if includeAuth {
		if ck := formatCookieHeader(creds.AuthCookies()); ck != "" {
			req.Header.Set("Cookie", ck)
		}
	}

	started := time.Now()
	resp, err := c.httpClient.Do(req)
	rtt := time.Since(started)
	if err != nil {
		if errors.Is(ctx.Err(), context.Canceled) {
			return sendResult{rtt: rtt}, ctx.Err()
		}
		isUncertain := uncertainAfterWrite && wroteRequest
		var ne net.Error
		if errors.As(err, &ne) && ne.Timeout() {
			if isUncertain {
				return sendResult{rtt: rtt}, newUncertainErr(ErrKindNetwork, "读取 AllCPP 响应超时", err)
			}
			return sendResult{rtt: rtt}, &CppError{Kind: ErrKindNetwork, Message: "连接 AllCPP 超时（请求未发出）", Cause: err}
		}
		if isUncertain {
			return sendResult{rtt: rtt}, newUncertainErr(ErrKindNetwork, "网络连接中断", err)
		}
		return sendResult{rtt: rtt}, &CppError{Kind: ErrKindNetwork, Message: fmt.Sprintf("网络请求失败：%v", err), Cause: err}
	}
	defer resp.Body.Close()

	body, readErr := decodeResponseBody(resp)
	rtt = time.Since(started)
	if readErr != nil {
		if errors.Is(ctx.Err(), context.Canceled) {
			return sendResult{resp: resp, rtt: rtt}, ctx.Err()
		}
		if uncertainAfterWrite {
			return sendResult{resp: resp, rtt: rtt}, newUncertainErr(ErrKindNetwork, "读取 AllCPP 响应中断", readErr)
		}
		return sendResult{resp: resp, rtt: rtt}, &CppError{Kind: ErrKindNetwork, Message: "读取 AllCPP 响应失败", Cause: readErr}
	}
	c.syncHTTPDate(resp)
	return sendResult{resp: resp, body: body, rtt: rtt}, nil
}

// SyncUser verifies credentials via GET https://user.allcpp.cn/rest/my.
func (c *Client) SyncUser(ctx context.Context) (models.Credentials, error) {
	creds := c.Credentials()
	if !creds.IsLoggedIn() {
		return creds, newErr(ErrKindAuth, "请先登录 AllCPP 账号")
	}
	c.mu.RLock()
	userBase := c.userBase
	c.mu.RUnlock()

	res, err := c.send(ctx, http.MethodGet, userBase+"/rest/my", nil, nil, true, false)
	if err != nil {
		return creds, err
	}
	data, err := decodeJSONResponse(res.resp, res.body, "auth", false)
	if err != nil {
		return creds, err
	}
	obj, ok := data.(map[string]any)
	if !ok {
		return creds, newErr(ErrKindProtocol, "无法解析 AllCPP 账号信息")
	}
	if inner, ok2 := obj["result"].(map[string]any); ok2 {
		obj = inner
	}
	uid := models.AsInt64(models.First(obj, "id", "userId"))
	if uid <= 0 {
		return creds, newErr(ErrKindAuth, "登录态未生效，请重新登录")
	}
	creds.UserID = uid
	creds.Nickname = models.AsString(models.First(obj, "nickname", "nickName", "name"))
	if acc := models.AsString(models.First(obj, "account", "phone", "mobile")); acc != "" {
		creds.Account = acc
	}
	creds.AccountStatus = int(models.AsInt64(models.First(obj, "accountStatus", "status")))
	creds.Verified = true
	creds.UpdatedAt = float64(time.Now().Unix())
	c.SetCredentials(creds)
	return creds, nil
}

// GetEvent fetches event details using the native App route.
func (c *Client) GetEvent(ctx context.Context, eventID int64) (models.EventInfo, error) {
	c.mu.RLock()
	webBase := c.webBase
	c.mu.RUnlock()

	res, err := c.send(
		ctx,
		http.MethodGet,
		webBase+protocol.AppEventDetailPath,
		url.Values{protocol.AppEventParam: {strconv.FormatInt(eventID, 10)}},
		nil,
		true,
		false,
	)
	if err != nil {
		return models.EventInfo{}, err
	}
	data, err := decodeJSONResponse(res.resp, res.body, "event", false)
	if err != nil {
		return models.EventInfo{}, err
	}
	obj, ok := data.(map[string]any)
	if !ok {
		return models.EventInfo{}, newErr(ErrKindAPI, "未找到该 CPP 活动，请检查活动 ID")
	}
	if inner, ok2 := obj["result"].(map[string]any); ok2 {
		obj = inner
	}
	if models.First(obj, "eventMainId", "id") == nil {
		return models.EventInfo{}, newErr(ErrKindAPI, "未找到该 CPP 活动，请检查活动 ID")
	}
	ev := models.EventInfoFromAPI(obj)
	if ev.ID <= 0 {
		return models.EventInfo{}, newErr(ErrKindAPI, "活动数据缺少 ID")
	}
	return ev, nil
}

// GetTicketData fetches the ticket catalogue for an event.
func (c *Client) GetTicketData(ctx context.Context, eventID int64) (models.TicketData, time.Duration, error) {
	c.mu.RLock()
	webBase := c.webBase
	c.mu.RUnlock()

	res, err := c.send(
		ctx,
		http.MethodGet,
		webBase+"/allcpp/ticket/getTicketTypeList.do",
		url.Values{"eventMainId": {strconv.FormatInt(eventID, 10)}},
		nil,
		true,
		false,
	)
	if err != nil {
		return models.TicketData{}, res.rtt, err
	}
	data, err := decodeJSONResponse(res.resp, res.body, "ticket", false)
	if err != nil {
		return models.TicketData{}, res.rtt, err
	}
	obj, ok := data.(map[string]any)
	if !ok {
		return models.TicketData{}, res.rtt, newErr(ErrKindProtocol, "无法解析票档数据")
	}
	if inner, ok2 := obj["result"].(map[string]any); ok2 {
		obj = inner
	}
	ticketMain, _ := obj["ticketMain"].(map[string]any)
	rawTickets, _ := obj["ticketTypeList"].([]any)
	if len(rawTickets) == 0 {
		rawTickets, _ = obj["tickets"].([]any)
	}

	evMap := map[string]any{
		"id":   models.First(ticketMain, "eventMainId"),
		"name": models.First(ticketMain, "eventName"),
	}
	if evMap["id"] == nil {
		evMap["id"] = eventID
	}
	if et := ticketMain["enterTime"]; et != nil {
		evMap["enterTime"] = et
	}

	tickets := make([]models.TicketType, 0, len(rawTickets))
	for _, raw := range rawTickets {
		m, ok := raw.(map[string]any)
		if !ok || models.AsInt64(models.First(m, "id", "ticketTypeId")) <= 0 {
			continue
		}
		tickets = append(tickets, models.TicketTypeFromAPI(m))
	}
	sort.Slice(tickets, func(i, j int) bool {
		if tickets[i].TicketMainID != tickets[j].TicketMainID {
			return tickets[i].TicketMainID < tickets[j].TicketMainID
		}
		if tickets[i].Square != tickets[j].Square {
			return tickets[i].Square < tickets[j].Square
		}
		if tickets[i].Price != tickets[j].Price {
			return tickets[i].Price < tickets[j].Price
		}
		return tickets[i].ID < tickets[j].ID
	})
	return models.TicketData{
		Event:      models.EventInfoFromAPI(evMap),
		Tickets:    tickets,
		TicketMain: ticketMain,
	}, res.rtt, nil
}

// GetPurchasers retrieves the saved real-name purchasers for the current account.
func (c *Client) GetPurchasers(ctx context.Context) ([]models.Purchaser, error) {
	c.mu.RLock()
	webBase := c.webBase
	c.mu.RUnlock()

	res, err := c.send(ctx, http.MethodGet, webBase+"/allcpp/user/purchaser/getList.do", nil, nil, true, false)
	if err != nil {
		return nil, err
	}
	data, err := decodeJSONResponse(res.resp, res.body, "purchaser", false)
	if err != nil {
		return nil, err
	}
	var list []any
	switch v := data.(type) {
	case []any:
		list = v
	case map[string]any:
		if arr, ok := v["result"].([]any); ok {
			list = arr
		} else if arr, ok := v["data"].([]any); ok {
			list = arr
		}
	default:
		return nil, newErr(ErrKindProtocol, "无法解析购票人列表")
	}
	out := make([]models.Purchaser, 0, len(list))
	for _, item := range list {
		m, ok := item.(map[string]any)
		if !ok || models.AsInt64(models.First(m, "id", "purchaserId")) <= 0 {
			continue
		}
		out = append(out, models.PurchaserFromAPI(m))
	}
	return out, nil
}

// Purchase submits a native iOS App Alipay order (POST /api/ticket/pay/ali.do)
// and returns the receipt along with the measured request RTT.
func (c *Client) Purchase(
	ctx context.Context,
	ticketID int64,
	count int,
	purchaserIDs []int64,
) (models.OrderReceipt, time.Duration, error) {
	if count <= 0 {
		return models.OrderReceipt{}, 0, newErr(ErrKindAPI, "购票数量必须大于 0")
	}
	idStrings := make([]string, 0, len(purchaserIDs))
	for _, pid := range purchaserIDs {
		if pid > 0 {
			idStrings = append(idStrings, strconv.FormatInt(pid, 10))
		}
	}
	signed, err := protocol.SignAppTicketNow(ticketID, c.Now().UnixMilli())
	if err != nil {
		return models.OrderReceipt{}, 0, newErr(ErrKindProtocol, err.Error())
	}

	payload := map[string]any{
		"timeStamp":    strconv.FormatInt(signed.Timestamp, 10),
		"nonce":        signed.Nonce,
		"sign":         signed.Signature,
		"ticketTypeId": strconv.FormatInt(ticketID, 10),
		"count":        count,
		"purchaserIds": strings.Join(idStrings, ","),
	}

	c.mu.RLock()
	webBase := c.webBase
	c.mu.RUnlock()

	res, err := c.send(ctx, http.MethodPost, webBase+protocol.AppOrderPath, nil, payload, true, true)
	if err != nil {
		return models.OrderReceipt{}, res.rtt, err
	}
	if res.resp.StatusCode >= 500 {
		msg := ""
		var errObj map[string]any
		if json.Unmarshal(trimBOM(res.body), &errObj) == nil && errObj != nil {
			msg, _ = extractErrorMessage(errObj)
		} else {
			msg = messageFromText(string(res.body))
		}
		if msg == "" {
			msg = fmt.Sprintf("AllCPP 下单服务异常（HTTP %d）", res.resp.StatusCode)
		}
		return models.OrderReceipt{}, res.rtt, newUncertainErr(ErrKindNetwork, msg, nil)
	}

	var parsed any
	if res.resp.StatusCode >= 400 {
		parsed, err = decodeJSONResponse(res.resp, res.body, "order", true)
		if err != nil {
			return models.OrderReceipt{}, res.rtt, err
		}
	} else {
		if err := json.Unmarshal(trimBOM(res.body), &parsed); err != nil {
			if isHTMLResponse(res.resp, res.body) {
				_, htmlErr := decodeJSONResponse(res.resp, res.body, "order", true)
				return models.OrderReceipt{}, res.rtt, htmlErr
			}
			return models.OrderReceipt{}, res.rtt, newUncertainErr(ErrKindProtocol, "无法解析 App 下单响应", err)
		}
	}

	obj, ok := parsed.(map[string]any)
	if !ok {
		return models.OrderReceipt{}, res.rtt, newUncertainErr(ErrKindProtocol, "无法解析 App 下单响应", nil)
	}
	failure, hasFailure := extractSuccessFlag(obj)
	msg, code := extractErrorMessage(obj)
	if (hasFailure && !failure) || res.resp.StatusCode >= 400 {
		if msg != "" {
			return models.OrderReceipt{}, res.rtt, classifyMessageError(msg, code)
		}
		return models.OrderReceipt{}, res.rtt, &CppError{Kind: ErrKindAPI, Message: "App 下单失败", Code: code}
	}

	resultObj, isResultObj := obj["result"].(map[string]any)
	var orderInfo, innerMsg string
	var orderID int64
	if isResultObj {
		orderInfo = models.AsString(models.First(resultObj, "orderInfo", "orderinfo", "payInfo"))
		orderID = positiveInt64(models.First(resultObj, "orderId", "orderid", "orderID"))
		innerMsg = models.AsString(models.First(resultObj, "message", "description"))
	}

	if hasFailure && failure {
		if resultObj == nil {
			resultObj = map[string]any{}
		}
		finalMsg := msg
		if finalMsg == "" {
			finalMsg = innerMsg
		}
		return models.OrderReceipt{
			Channel:    "alipay",
			OrderID:    orderID,
			PayPayload: orderInfo,
			Message:    finalMsg,
			Raw:        resultObj,
		}, res.rtt, nil
	}

	if isResultObj && (orderInfo != "" || orderID > 0) {
		finalMsg := msg
		if finalMsg == "" {
			finalMsg = innerMsg
		}
		return models.OrderReceipt{
			Channel:    "alipay",
			OrderID:    orderID,
			PayPayload: orderInfo,
			Message:    finalMsg,
			Raw:        resultObj,
		}, res.rtt, nil
	}
	if innerMsg != "" {
		return models.OrderReceipt{}, res.rtt, classifyMessageError(innerMsg, code)
	}
	return models.OrderReceipt{}, res.rtt, newUncertainErr(ErrKindProtocol, "App 下单响应缺少明确的成功标识", nil)
}

// ---------------------------------------------------------------------------
// Response decoding and error classification
// ---------------------------------------------------------------------------

func decodeResponseBody(resp *http.Response) ([]byte, error) {
	enc := strings.ToLower(strings.TrimSpace(resp.Header.Get("Content-Encoding")))
	var reader io.Reader = resp.Body
	switch enc {
	case "br":
		reader = brotli.NewReader(resp.Body)
	case "gzip":
		gr, err := gzip.NewReader(resp.Body)
		if err != nil {
			return nil, err
		}
		defer gr.Close()
		reader = gr
	case "deflate":
		zr, err := zlib.NewReader(resp.Body)
		if err == nil {
			defer zr.Close()
			reader = zr
		} else {
			fr := flate.NewReader(resp.Body)
			defer fr.Close()
			reader = fr
		}
	}
	return io.ReadAll(io.LimitReader(reader, 8<<20))
}

func trimBOM(b []byte) []byte {
	return bytes.TrimPrefix(b, []byte{0xEF, 0xBB, 0xBF})
}

func isHTMLResponse(resp *http.Response, body []byte) bool {
	ct := strings.ToLower(resp.Header.Get("Content-Type"))
	if strings.Contains(ct, "text/html") || strings.Contains(ct, "application/xhtml") {
		return true
	}
	trimmed := strings.ToLower(strings.TrimLeft(string(trimBOM(body)), " \r\n\t"))
	for _, prefix := range htmlPrefixes {
		if strings.HasPrefix(trimmed, prefix) {
			return true
		}
	}
	return false
}

func messageFromText(text string) string {
	stripped := strings.TrimLeft(strings.TrimPrefix(text, "\ufeff"), " \r\n\t")
	if strings.HasPrefix(stripped, "<") {
		plain := scriptRE.ReplaceAllString(stripped, " ")
		plain = tagRE.ReplaceAllString(plain, " ")
		plain = strings.TrimSpace(wsRE.ReplaceAllString(plain, " "))
		for _, marker := range []string{"系统异常", "请先登录", "请登录", "登录失败"} {
			if strings.Contains(plain, marker) {
				if strings.Contains(marker, "登录") {
					return "登录态已失效，请重新登录"
				}
				return marker
			}
		}
		for _, marker := range []string{"success", "您已", "页面将在"} {
			if strings.Contains(plain, marker) {
				return plain
			}
		}
		return ""
	}
	return strings.TrimSpace(stripped)
}

func htmlAuthError(resp *http.Response, body []byte) *CppError {
	text := string(body)
	finalURL := ""
	if resp.Request != nil && resp.Request.URL != nil {
		finalURL = strings.ToLower(resp.Request.URL.String())
	}
	if strings.Contains(finalURL, "/login") || strings.Contains(finalURL, "return_url=") {
		return newErr(ErrKindAuth, "登录态已失效，请重新登录并更新登录态")
	}
	if strings.Contains(text, "登录") || strings.Contains(strings.ToLower(text), "login") {
		return newErr(ErrKindAuth, "登录态已失效，请重新登录并更新登录态")
	}
	if strings.Contains(text, "人机") || strings.Contains(text, "验证") || strings.Contains(text, "滑块") {
		return newErr(ErrKindChallenge, "AllCPP 要求完成人机校验；请到官网/APP 手动完成后再试")
	}
	isPost := resp.Request != nil && strings.EqualFold(resp.Request.Method, http.MethodPost)
	return &CppError{
		Kind:      ErrKindProtocol,
		Message:   "AllCPP 返回了网页而不是接口数据，可能触发了风控；请稍后重试或更新登录态",
		Uncertain: isPost,
	}
}

func extractSuccessFlag(obj map[string]any) (bool, bool) {
	for _, key := range []string{"isSuccess", "success"} {
		if val, exists := obj[key]; exists {
			return models.AsBool(val), true
		}
	}
	return false, false
}

func extractErrorMessage(obj map[string]any) (string, string) {
	code := models.AsString(models.First(obj, "code", "errorCode"))
	msg := models.AsString(models.First(obj, "message", "msg"))
	okFlag, hasFlag := extractSuccessFlag(obj)
	hasErrCode := code != "" && code != "0" && code != "200"
	if msg == "" && ((hasFlag && !okFlag) || hasErrCode) {
		msg = models.AsString(obj["description"])
	}
	return msg, code
}

func hasPayload(obj map[string]any) bool {
	keys := []string{
		"result", "data", "token", "ticketTypeList", "ticketMain",
		"list", "id", "ticketName", "eventName", "remainderNum", "eventMainId",
	}
	for _, k := range keys {
		val, exists := obj[k]
		if !exists || val == nil {
			continue
		}
		if k == "result" || k == "data" {
			switch x := val.(type) {
			case bool:
				if !x {
					continue
				}
			case float64:
				if x == 0 {
					continue
				}
			case string:
				if x == "" {
					continue
				}
			case []any:
				if len(x) == 0 {
					continue
				}
			case map[string]any:
				if len(x) == 0 {
					continue
				}
			}
		}
		return true
	}
	return false
}

func containsAny(text string, hints []string) bool {
	for _, h := range hints {
		if strings.Contains(text, h) {
			return true
		}
	}
	return false
}

func classifyMessageError(message, code string) *CppError {
	text := strings.TrimSpace(message)
	lower := strings.ToLower(text)
	if containsAny(text, protocol.BlockedMessageHints) {
		if text == "" {
			text = "AllCPP 要求完成人机校验"
		}
		return &CppError{Kind: ErrKindChallenge, Message: text, Code: code}
	}
	if containsAny(text, protocol.AuthMessageHints) || strings.Contains(lower, "login") {
		if text == "" {
			text = "请先登录 AllCPP"
		}
		return &CppError{Kind: ErrKindAuth, Message: text, Code: code}
	}
	if containsAny(text, protocol.SoldOutHints) {
		return &CppError{Kind: ErrKindSoldOut, Message: text, Code: code}
	}
	if containsAny(text, protocol.NotStartedHints) {
		return &CppError{Kind: ErrKindNotStarted, Message: text, Code: code}
	}
	if containsAny(text, protocol.LimitHints) {
		return &CppError{Kind: ErrKindLimit, Message: text, Code: code}
	}
	// Check congestion BEFORE rate limit so "通道拥挤，请稍后再试" is classified as
	// ErrKindCongestion and NEVER triggers exponential backoff!
	if containsAny(text, protocol.CongestionHints) {
		return &CppError{Kind: ErrKindCongestion, Message: text, Code: code}
	}
	if containsAny(text, protocol.RateLimitHints) {
		return &CppError{Kind: ErrKindRateLimit, Message: text, Code: code}
	}
	if text == "" {
		text = "AllCPP 接口返回错误"
	}
	return &CppError{Kind: ErrKindAPI, Message: text, Code: code}
}

func decodeJSONResponse(resp *http.Response, body []byte, purpose string, uncertain bool) (any, error) {
	if isHTMLResponse(resp, body) {
		if purpose == "ticket" || purpose == "purchaser" || purpose == "order" {
			return nil, htmlAuthError(resp, body)
		}
		text := string(body)
		if strings.Contains(text, "登录") || strings.Contains(strings.ToLower(text), "login") {
			return nil, newErr(ErrKindAuth, "登录态已失效，请重新登录")
		}
		return nil, &CppError{
			Kind:      ErrKindProtocol,
			Message:   "AllCPP 接口返回了 HTML 页面，可能触发了风控；请稍后重试",
			Uncertain: uncertain,
		}
	}

	var data any
	if err := json.Unmarshal(trimBOM(body), &data); err != nil {
		msg := messageFromText(string(body))
		if resp.StatusCode >= 500 {
			if msg == "" {
				msg = "AllCPP 服务器错误"
			}
			return nil, &CppError{Kind: ErrKindNetwork, Message: msg, Uncertain: uncertain}
		}
		if resp.StatusCode == 401 || resp.StatusCode == 403 {
			if containsAny(msg, protocol.CongestionHints) {
				return nil, newErr(ErrKindCongestion, msg)
			}
			if msg == "" {
				msg = "登录态已失效，请重新登录"
			}
			return nil, newErr(ErrKindAuth, msg)
		}
		if resp.StatusCode == 429 {
			if msg == "" {
				msg = "操作过于频繁，请稍后再试"
			}
			return nil, newErr(ErrKindRateLimit, msg)
		}
		if msg != "" {
			return nil, classifyMessageError(msg, "")
		}
		return nil, &CppError{
			Kind:      ErrKindProtocol,
			Message:   fmt.Sprintf("AllCPP 返回了无法解析的响应（HTTP %d）", resp.StatusCode),
			Uncertain: uncertain,
		}
	}

	obj, isMap := data.(map[string]any)
	var msg, code string
	var okFlag, hasFlag bool
	if isMap {
		msg, code = extractErrorMessage(obj)
		okFlag, hasFlag = extractSuccessFlag(obj)
	}

	if resp.StatusCode == 401 {
		if msg == "" {
			msg = "登录态已失效，请重新登录"
		}
		return nil, newErr(ErrKindAuth, msg)
	}
	if resp.StatusCode == 403 {
		if containsAny(msg, protocol.BlockedMessageHints) {
			return nil, newErr(ErrKindChallenge, msg)
		}
		// AllCPP native gateway returns HTTP 403 for "通道拥挤" traffic shedding.
		if containsAny(msg, protocol.CongestionHints) {
			if msg == "" {
				msg = "通道拥挤，请稍后再试"
			}
			return nil, newErr(ErrKindCongestion, msg)
		}
		if containsAny(msg, protocol.RateLimitHints) {
			if msg == "" {
				msg = "操作过于频繁，请稍后再试"
			}
			return nil, newErr(ErrKindRateLimit, msg)
		}
		if msg == "" {
			msg = "请求被拒绝，可能是登录态失效或风控"
		}
		return nil, newErr(ErrKindAuth, msg)
	}
	if resp.StatusCode == 429 {
		if msg == "" {
			msg = "操作过于频繁，请稍后再试"
		}
		return nil, newErr(ErrKindRateLimit, msg)
	}
	if resp.StatusCode >= 500 {
		if msg != "" {
			return nil, classifyMessageError(msg, code)
		}
		return nil, &CppError{
			Kind:      ErrKindNetwork,
			Message:   fmt.Sprintf("AllCPP 服务器错误（HTTP %d）", resp.StatusCode),
			Uncertain: uncertain,
		}
	}
	if resp.StatusCode >= 400 {
		if msg != "" {
			return nil, classifyMessageError(msg, code)
		}
		return nil, &CppError{
			Kind:      ErrKindProtocol,
			Message:   fmt.Sprintf("AllCPP 请求失败（HTTP %d）", resp.StatusCode),
			Uncertain: uncertain,
		}
	}
	if hasFlag && !okFlag {
		if msg != "" {
			return nil, classifyMessageError(msg, code)
		}
		return nil, newErr(ErrKindAPI, "AllCPP 接口返回失败")
	}
	if isMap && msg != "" && !(hasFlag && okFlag) && !hasPayload(obj) {
		return nil, classifyMessageError(msg, code)
	}
	return data, nil
}

func positiveInt64(v any) int64 {
	n := models.AsInt64(v)
	if n > 0 {
		return n
	}
	return 0
}
