package cppclient

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/cookiejar"
	"net/url"
	"regexp"
	"strings"
	"time"

	"github.com/eeetechen/cpp-ticket/internal/models"
	"github.com/eeetechen/cpp-ticket/internal/protocol"
)

const (
	bootstrapPath = "/api/event/getRecommendEventMain.do"
)

var (
	cnPhoneRE   = regexp.MustCompile(`^1\d{10}$`)
	intlPhoneRE = regexp.MustCompile(`^\d{5,15}$`)
)

// AuthClient handles the stateful native iOS App SMS login flow:
// 1. bootstrap anonymous device cookies
// 2. check phone registration
// 3. send SMS code
// 4. exchange SMS code for native App credentials
type AuthClient struct {
	Profile      protocol.AppDeviceProfile
	WebBase      string
	UserBase     string
	HTTP         *http.Client
	Jar          *cookiejar.Jar
	bootstrapped bool
}

func NewAuthClient(profile protocol.AppDeviceProfile) *AuthClient {
	jar, _ := cookiejar.New(nil)
	return &AuthClient{
		Profile:  profile.Normalized(),
		WebBase:  protocol.WebBase,
		UserBase: protocol.UserBase,
		Jar:      jar,
		HTTP: &http.Client{
			Jar:     jar,
			Timeout: protocol.DefaultHTTPTimeout,
			Transport: &http.Transport{
				MaxIdleConns:        8,
				MaxIdleConnsPerHost: 4,
				IdleConnTimeout:     60 * time.Second,
			},
		},
	}
}

func (a *AuthClient) do(ctx context.Context, method, rawURL string, query url.Values, form url.Values) (*http.Response, []byte, error) {
	u, err := url.Parse(rawURL)
	if err != nil {
		return nil, nil, newErr(ErrKindNetwork, "登录请求 URL 无效")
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

	var bodyReader *strings.Reader
	contentType := ""
	if form != nil {
		bodyReader = strings.NewReader(form.Encode())
		contentType = "application/x-www-form-urlencoded"
	} else {
		bodyReader = strings.NewReader("")
	}

	req, err := http.NewRequestWithContext(ctx, method, u.String(), bodyReader)
	if err != nil {
		return nil, nil, newErr(ErrKindNetwork, "创建登录请求失败")
	}
	a.Profile.ApplyHeaders(req.Header, contentType)
	resp, err := a.HTTP.Do(req)
	if err != nil {
		return nil, nil, newErr(ErrKindNetwork, "连接 AllCPP 登录服务失败，请检查网络")
	}
	defer resp.Body.Close()
	body, err := decodeResponseBody(resp)
	if err != nil {
		return resp, nil, newErr(ErrKindNetwork, "读取 AllCPP 登录响应失败")
	}
	return resp, body, nil
}

// Bootstrap fetches anonymous native device cookies.
func (a *AuthClient) Bootstrap(ctx context.Context) error {
	resp, _, err := a.do(ctx, http.MethodGet, a.WebBase+bootstrapPath, url.Values{"type": {"0"}}, nil)
	if err != nil {
		return err
	}
	if resp.StatusCode >= 400 {
		return newErr(ErrKindNetwork, fmt.Sprintf("初始化原生 App 匿名会话失败（HTTP %d）", resp.StatusCode))
	}
	a.bootstrapped = true
	return nil
}

func (a *AuthClient) ensureBootstrap(ctx context.Context) error {
	if !a.bootstrapped {
		return a.Bootstrap(ctx)
	}
	return nil
}

func normalisePhone(phone, country string) (string, string, error) {
	phone = strings.TrimSpace(phone)
	country = strings.TrimLeft(strings.TrimSpace(country), "+")
	if country == "" {
		country = "86"
	}
	if phone == "" {
		return "", "", newErr(ErrKindAuth, "请输入手机号")
	}
	if country == "86" && !cnPhoneRE.MatchString(phone) {
		return "", "", newErr(ErrKindAuth, "请输入正确的 11 位中国大陆手机号")
	}
	if country != "86" && !intlPhoneRE.MatchString(phone) {
		return "", "", newErr(ErrKindAuth, "手机号格式不正确")
	}
	return country, phone, nil
}

// CheckPhone checks whether a phone number belongs to a registered AllCPP account.
func (a *AuthClient) CheckPhone(ctx context.Context, phone, country string) (bool, error) {
	if err := a.ensureBootstrap(ctx); err != nil {
		return false, err
	}
	country, phone, err := normalisePhone(phone, country)
	if err != nil {
		return false, err
	}
	resp, body, err := a.do(ctx, http.MethodGet, a.UserBase+"/api/checkAccount/phone", url.Values{
		"country": {country},
		"phone":   {phone},
	}, nil)
	if err != nil {
		return false, err
	}
	if resp.StatusCode >= 400 {
		return false, newErr(ErrKindAPI, friendlyAuthError(body, "检查手机号失败，请稍后重试"))
	}
	var parsed any
	if json.Unmarshal(trimBOM(body), &parsed) == nil {
		switch v := parsed.(type) {
		case bool:
			return v, nil
		case map[string]any:
			for _, key := range []string{"result", "data", "exists"} {
				if bv, ok := v[key].(bool); ok {
					return bv, nil
				}
			}
			msg, _ := authErrorMessage(v)
			if strings.Contains(msg, "不存在") || strings.Contains(msg, "未注册") {
				return false, nil
			}
		}
	}
	text := strings.ToLower(strings.TrimSpace(string(body)))
	if text == "true" {
		return true, nil
	}
	if text == "false" {
		return false, nil
	}
	return false, newErr(ErrKindProtocol, "无法解析手机号检查结果")
}

// SendSMSCode requests an SMS verification code via the native App endpoint.
func (a *AuthClient) SendSMSCode(ctx context.Context, phone, country string) (string, error) {
	if err := a.ensureBootstrap(ctx); err != nil {
		return "", err
	}
	country, phone, err := normalisePhone(phone, country)
	if err != nil {
		return "", err
	}
	resp, body, err := a.do(ctx, http.MethodGet, a.UserBase+"/api/code/phone", url.Values{
		"country": {country},
		"phone":   {phone},
	}, nil)
	if err != nil {
		return "", err
	}
	var msg string
	failure := false
	var obj map[string]any
	if json.Unmarshal(trimBOM(body), &obj) == nil && obj != nil {
		msg, _ = authErrorMessage(obj)
		if v, ok := obj["success"].(bool); ok && !v {
			failure = true
		}
		if v, ok := obj["isSuccess"].(bool); ok && !v {
			failure = true
		}
	} else {
		msg = messageFromText(string(body))
	}
	text := strings.TrimSpace(string(body))
	if resp.StatusCode < 400 && !failure &&
		(strings.Contains(strings.ToUpper(text), "SUCCESS") ||
			strings.Contains(text, "成功") ||
			strings.Contains(msg, "成功") ||
			strings.Contains(strings.ToLower(msg), "success")) {
		if msg != "" {
			return msg, nil
		}
		return "验证码已发送", nil
	}
	checkText := msg
	if checkText == "" {
		checkText = text
	}
	if resp.StatusCode == 429 || containsAny(checkText, protocol.RateLimitHints) {
		if msg == "" {
			msg = "验证码发送过于频繁，请稍后再试"
		}
		return "", newErr(ErrKindRateLimit, msg)
	}
	if msg == "" {
		msg = friendlyAuthError(body, "验证码发送失败")
	}
	return "", newErr(ErrKindAPI, msg)
}

// LoginWithCode exchanges the SMS code for native App credentials.
func (a *AuthClient) LoginWithCode(ctx context.Context, phone, code, country string) (models.Credentials, error) {
	if err := a.ensureBootstrap(ctx); err != nil {
		return models.Credentials{}, err
	}
	country, phone, err := normalisePhone(phone, country)
	if err != nil {
		return models.Credentials{}, err
	}
	code = strings.TrimSpace(code)
	if code == "" {
		return models.Credentials{}, newErr(ErrKindAuth, "请输入短信验证码")
	}
	resp, body, err := a.do(ctx, http.MethodPost, a.UserBase+"/api/login/phone/code", nil, url.Values{
		"country":   {country},
		"phone":     {phone},
		"phoneCode": {code},
	})
	if err != nil {
		return models.Credentials{}, err
	}
	var obj map[string]any
	if err := json.Unmarshal(trimBOM(body), &obj); err != nil || obj == nil {
		return models.Credentials{}, newErr(ErrKindAuth, friendlyAuthError(body, "短信登录失败，请检查验证码"))
	}
	failure := false
	if v, ok := obj["success"].(bool); ok && !v {
		failure = true
	}
	if v, ok := obj["isSuccess"].(bool); ok && !v {
		failure = true
	}
	msg, _ := authErrorMessage(obj)
	if resp.StatusCode >= 400 || failure {
		if msg == "" {
			msg = "短信验证码错误或已过期，请重新获取"
		}
		return models.Credentials{}, newErr(ErrKindAuth, msg)
	}
	token := strings.TrimSpace(models.AsString(obj["token"]))
	if token == "" {
		if msg == "" {
			msg = "登录接口没有返回 token，请稍后重试"
		}
		return models.Credentials{}, newErr(ErrKindAuth, msg)
	}
	cookieToken := QuoteToken(token)
	cookies := a.SessionCookies()
	cookies["token"] = cookieToken
	return models.Credentials{
		Token:     cookieToken,
		Account:   phone,
		Cookies:   cookies,
		UpdatedAt: float64(time.Now().Unix()),
		Verified:  false,
	}, nil
}

// QuoteToken wraps a raw token in JSON double quotes matching the native iOS App Cookie format.
func QuoteToken(token string) string {
	t := strings.TrimSpace(token)
	if len(t) >= 2 && strings.HasPrefix(t, `"`) && strings.HasSuffix(t, `"`) {
		return t
	}
	encoded, err := json.Marshal(t)
	if err != nil {
		return `"` + t + `"`
	}
	return string(encoded)
}

// SessionCookies flattens cookies from the auth jar, prioritizing www.allcpp.cn over user.allcpp.cn.
func (a *AuthClient) SessionCookies() map[string]string {
	out := map[string]string{}
	if a.Jar == nil {
		return out
	}
	urls := []string{a.WebBase, a.UserBase}
	for _, raw := range urls {
		u, err := url.Parse(raw)
		if err != nil {
			continue
		}
		for _, ck := range a.Jar.Cookies(u) {
			if ck.Name == "" || ck.Value == "" {
				continue
			}
			if _, exists := out[ck.Name]; !exists {
				out[ck.Name] = ck.Value
			}
		}
	}
	return out
}

func authErrorMessage(obj map[string]any) (string, string) {
	code := models.AsString(models.First(obj, "code", "errorCode"))
	msg := models.AsString(models.First(obj, "message", "msg"))
	failure := false
	if v, ok := obj["success"].(bool); ok && !v {
		failure = true
	}
	if v, ok := obj["isSuccess"].(bool); ok && !v {
		failure = true
	}
	hasErrCode := code != "" && code != "0" && code != "200"
	if msg == "" && (failure || hasErrCode) {
		msg = models.AsString(obj["description"])
	}
	return msg, code
}

func friendlyAuthError(body []byte, fallback string) string {
	var obj map[string]any
	if json.Unmarshal(trimBOM(body), &obj) == nil && obj != nil {
		if msg, _ := authErrorMessage(obj); msg != "" {
			return msg
		}
	}
	if msg := messageFromText(string(body)); msg != "" {
		return msg
	}
	return fallback
}
