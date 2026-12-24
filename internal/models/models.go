package models

import (
	"errors"
	"fmt"
	"math"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"

	"github.com/eeetechen/cpp-ticket/internal/protocol"
)

var (
	CNLocation = time.FixedZone("Asia/Shanghai", 8*3600)

	idOnlyRE     = regexp.MustCompile(`^\d{1,12}$`)
	pathIDRE     = regexp.MustCompile(`(?:/|^)(\d{2,12})(?:[/?.&#]|$)`)
	numericRE    = regexp.MustCompile(`^-?\d+(?:\.\d+)?$`)
	imageFileRE  = regexp.MustCompile(`(?i)^\d+\.(?:png|jpe?g|gif)$`)
	htmlTagRE    = regexp.MustCompile(`(?s)<[^>]+>`)
	scriptTagRE  = regexp.MustCompile(`(?is)<script[^>]*>.*?</script>|<style[^>]*>.*?</style>`)
	whitespaceRE = regexp.MustCompile(`\s+`)

	eventQueryKeys = []string{"event", "eventmainid", "eventid", "event_id", "id"}

	timeLayouts = []string{
		"2006-01-02 15:04:05.999999999",
		"2006-01-02 15:04:05",
		"2006-01-02 15:04",
		"2006-01-02T15:04:05.999999999",
		"2006-01-02T15:04:05",
		"2006-01-02T15:04",
		"2006/01/02 15:04:05.999999999",
		"2006/01/02 15:04:05",
		"2006/01/02 15:04",
		"20060102 150405",
		"20060102150405",
	}
)

// MaskPhone hides the middle digits of a phone number.
func MaskPhone(value string) string {
	text := strings.TrimSpace(value)
	if len(text) >= 7 {
		return text[:3] + "****" + text[len(text)-4:]
	}
	if len(text) >= 3 {
		return text[:1] + "***" + text[len(text)-1:]
	}
	if text == "" {
		return "-"
	}
	return text
}

// MaskAccount masks a phone number, email, or account string for display.
func MaskAccount(value string) string {
	text := strings.TrimSpace(value)
	if text == "" {
		return "未记录账号"
	}
	if strings.Contains(text, "@") {
		parts := strings.SplitN(text, "@", 2)
		if len(parts[0]) > 2 {
			return parts[0][:2] + "***@" + parts[1]
		}
		return "***@" + parts[1]
	}
	allDigits := true
	for _, r := range text {
		if !unicode.IsDigit(r) {
			allDigits = false
			break
		}
	}
	if allDigits {
		return MaskPhone(text)
	}
	if len(text) > 2 {
		return text[:2] + "***"
	}
	return "***"
}

// MaskIDCard masks an identity card number for display.
func MaskIDCard(value string) string {
	text := strings.TrimSpace(value)
	if text == "" {
		return "未提供证件号"
	}
	if strings.Contains(text, "*") {
		return text
	}
	var b strings.Builder
	for _, r := range text {
		if unicode.IsLetter(r) || unicode.IsDigit(r) {
			b.WriteRune(r)
		}
	}
	compact := b.String()
	if len(compact) <= 4 {
		return strings.Repeat("*", len(text))
	}
	stars := len(compact) - 7
	if stars < 4 {
		stars = 4
	}
	return compact[:3] + strings.Repeat("*", stars) + compact[len(compact)-4:]
}

// PlainText strips HTML tags and collapses whitespace.
func PlainText(value string, limit int) string {
	text := scriptTagRE.ReplaceAllString(value, " ")
	text = htmlTagRE.ReplaceAllString(text, " ")
	text = whitespaceRE.ReplaceAllString(text, " ")
	text = strings.TrimSpace(text)
	if limit > 0 {
		runes := []rune(text)
		if len(runes) > limit {
			return strings.TrimSpace(string(runes[:limit])) + "…"
		}
	}
	return text
}

// ImageURL normalizes AllCPP relative image paths into full HTTPS URLs.
func ImageURL(value any) string {
	var text string
	switch v := value.(type) {
	case map[string]any:
		text = AsString(v["picUrl"])
	default:
		text = AsString(value)
	}
	text = strings.TrimSpace(text)
	if text == "" {
		return ""
	}
	if strings.HasPrefix(text, "http://") || strings.HasPrefix(text, "https://") {
		return text
	}
	if strings.HasPrefix(text, "//") {
		return "https:" + text
	}
	if strings.HasPrefix(text, "upload/") {
		return "https://imagecdn3.allcpp.cn/" + text
	}
	if imageFileRE.MatchString(text) {
		return "https://imagecdn3.allcpp.cn/upload/" + text
	}
	if strings.HasPrefix(text, "/") {
		return "https://imagecdn3.allcpp.cn/upload" + text
	}
	return "https://imagecdn3.allcpp.cn/upload/" + text
}

// ParseEventID extracts an AllCPP event ID from a numeric ID or web/app URL.
func ParseEventID(value string) (int64, error) {
	text := strings.TrimSpace(value)
	if text == "" {
		return 0, errors.New("请输入 CPP 活动链接或活动 ID")
	}
	if idOnlyRE.MatchString(text) {
		id, err := strconv.ParseInt(text, 10, 64)
		if err != nil || id <= 0 {
			return 0, errors.New("活动 ID 无效")
		}
		return id, nil
	}

	parsed, err := url.Parse(text)
	if err == nil {
		var queryCandidates []string
		if parsed.RawQuery != "" {
			queryCandidates = append(queryCandidates, parsed.RawQuery)
		}
		if idx := strings.Index(parsed.Fragment, "?"); idx >= 0 {
			queryCandidates = append(queryCandidates, parsed.Fragment[idx+1:])
		}
		for _, rawQ := range queryCandidates {
			values, qErr := url.ParseQuery(rawQ)
			if qErr != nil {
				continue
			}
			lowered := make(map[string][]string, len(values))
			for k, v := range values {
				lowered[strings.ToLower(k)] = v
			}
			for _, key := range eventQueryKeys {
				if vals := lowered[key]; len(vals) > 0 {
					cand := strings.TrimSpace(vals[0])
					if idOnlyRE.MatchString(cand) {
						id, pErr := strconv.ParseInt(cand, 10, 64)
						if pErr == nil && id > 0 {
							return id, nil
						}
					}
				}
			}
		}

		if strings.Contains(strings.ToLower(parsed.Host), "allcpp") || parsed.Scheme != "" {
			if m := pathIDRE.FindStringSubmatch(text); len(m) >= 2 {
				id, pErr := strconv.ParseInt(m[1], 10, 64)
				if pErr == nil && id > 0 {
					return id, nil
				}
			}
		}
	}

	return 0, errors.New("没能从输入中识别活动 ID；请粘贴带有 event=... 的 CPP 活动链接或直接填数字")
}

// ParseTimeMS converts an AllCPP timestamp (epoch ms/s or Beijing-time string with optional ms) to epoch milliseconds.
func ParseTimeMS(value any) int64 {
	if value == nil {
		return 0
	}
	switch v := value.(type) {
	case int:
		return normalizeEpoch(int64(v))
	case int64:
		return normalizeEpoch(v)
	case float64:
		return normalizeEpoch(int64(v))
	case time.Time:
		if v.IsZero() {
			return 0
		}
		return v.UnixMilli()
	}
	text := strings.TrimSpace(AsString(value))
	if text == "" || text == "0" || strings.EqualFold(text, "null") || strings.EqualFold(text, "none") {
		return 0
	}
	if numericRE.MatchString(text) {
		f, err := strconv.ParseFloat(text, 64)
		if err != nil {
			return 0
		}
		return normalizeEpoch(int64(f))
	}

	// Support RFC3339 / ISO strings with timezone first
	iso := strings.ReplaceAll(text, "/", "-")
	for _, layout := range []string{time.RFC3339Nano, time.RFC3339, "2006-01-02 15:04:05.999999999Z07:00", "2006-01-02 15:04:05Z07:00"} {
		if parsed, err := time.Parse(layout, iso); err == nil {
			return int64(math.Round(float64(parsed.UnixNano()) / 1e6))
		}
	}
	for _, layout := range timeLayouts {
		if parsed, err := time.ParseInLocation(layout, iso, CNLocation); err == nil {
			return int64(math.Round(float64(parsed.UnixNano()) / 1e6))
		}
	}
	return 0
}

func normalizeEpoch(num int64) int64 {
	if num <= 0 {
		return 0
	}
	if num < 10_000_000_000 {
		return num * 1000
	}
	return num
}

// FormatTimeMS formats epoch milliseconds in Beijing time (UTC+8).
func FormatTimeMS(ms int64, includeMS bool) string {
	if ms <= 0 {
		return ""
	}
	sec := ms / 1000
	rem := ms % 1000
	if rem < 0 {
		rem += 1000
		sec--
	}
	base := time.Unix(sec, 0).In(CNLocation).Format("2006-01-02 15:04:05")
	if includeMS || rem != 0 {
		return fmt.Sprintf("%s.%03d", base, rem)
	}
	return base
}

// ParseStartTime parses a user-supplied Beijing-time start time into epoch milliseconds.
func ParseStartTime(value string) (int64, error) {
	text := strings.TrimSpace(value)
	if text == "" {
		return 0, nil
	}
	ms := ParseTimeMS(text)
	if ms <= 0 {
		return 0, errors.New("开售时间格式不正确，请使用 2026-12-24 20:00:00.000 或 2026-12-24 20:00:00")
	}
	return ms, nil
}

// Credentials stores AllCPP authentication state. Compatible with Python ~/.cpp-ticket/credentials.json.
type Credentials struct {
	Token         string            `json:"token"`
	Account       string            `json:"account"`
	UserID        int64             `json:"user_id"`
	Nickname      string            `json:"nickname"`
	AccountStatus int               `json:"account_status"`
	Cookies       map[string]string `json:"cookies"`
	UpdatedAt     float64           `json:"updated_at"`
	Verified      bool              `json:"verified"`
}

func (c Credentials) IsLoggedIn() bool {
	hasToken := strings.TrimSpace(c.Token) != "" || strings.TrimSpace(c.Cookies["token"]) != ""
	return hasToken && len(c.Cookies) > 0
}

func (c Credentials) AuthCookies() map[string]string {
	out := make(map[string]string, len(c.Cookies)+1)
	for k, v := range c.Cookies {
		if k != "" && v != "" {
			out[k] = v
		}
	}
	if c.Token != "" {
		out["token"] = c.Token
	}
	return out
}

func (c Credentials) SafeSummary() string {
	if !c.IsLoggedIn() {
		return "未登录"
	}
	name := c.Nickname
	if name == "" {
		name = MaskAccount(c.Account)
	}
	if name == "" {
		name = "CPP 账号"
	}
	if c.Account != "" && c.Nickname != "" {
		return fmt.Sprintf("已登录：%s（%s）", name, MaskAccount(c.Account))
	}
	return fmt.Sprintf("已登录：%s", name)
}

// AccountStatusView is a sanitized view of Credentials safe for frontend display (never includes token/cookies).
type AccountStatusView struct {
	LoggedIn      bool   `json:"loggedIn"`
	UserID        int64  `json:"userId"`
	Nickname      string `json:"nickname"`
	MaskedAccount string `json:"maskedAccount"`
	AccountStatus int    `json:"accountStatus"`
	Verified      bool   `json:"verified"`
	NeedsQuiz     bool   `json:"needsQuiz"`
}

func (c Credentials) PublicView() AccountStatusView {
	return AccountStatusView{
		LoggedIn:      c.IsLoggedIn(),
		UserID:        c.UserID,
		Nickname:      c.Nickname,
		MaskedAccount: MaskAccount(c.Account),
		AccountStatus: c.AccountStatus,
		Verified:      c.Verified,
		NeedsQuiz:     c.AccountStatus == 2,
	}
}

type EventInfo struct {
	ID          int64  `json:"id"`
	Name        string `json:"name"`
	TypeID      int64  `json:"typeId"`
	TypeName    string `json:"typeName"`
	ShortName   string `json:"shortName"`
	City        string `json:"city"`
	Area        string `json:"area"`
	Venue       string `json:"venue"`
	Address     string `json:"address"`
	StartMS     int64  `json:"startMs"`
	EndMS       int64  `json:"endMs"`
	DateRange   string `json:"dateRange"`
	Place       string `json:"place"`
	LogoURL     string `json:"logoUrl"`
	Description string `json:"description"`
	DetailURL   string `json:"detailUrl"`
}

func EventInfoFromAPI(data map[string]any) EventInfo {
	id := AsInt64(First(data, "id", "eventMainId", "eventId"))
	startMS := ParseTimeMS(First(data, "enterTime", "startTime"))
	endMS := ParseTimeMS(First(data, "endTime", "endTimeMs"))
	city := AsString(data["cityName"])
	area := AsString(data["areaName"])
	venue := AsString(First(data, "enterAddress", "address"))
	address := AsString(data["address"])

	var placeParts []string
	for _, p := range []string{city, area, venue} {
		if strings.TrimSpace(p) != "" {
			placeParts = append(placeParts, strings.TrimSpace(p))
		}
	}
	place := strings.Join(placeParts, " · ")
	if place == "" {
		place = "地点待定"
	}

	startStr := FormatTimeMS(startMS, false)
	endStr := FormatTimeMS(endMS, false)
	dateRange := "时间待定"
	if startStr != "" && endStr != "" {
		dateRange = startStr + " ~ " + endStr
	} else if startStr != "" {
		dateRange = startStr
	} else if endStr != "" {
		dateRange = endStr
	}

	return EventInfo{
		ID:          id,
		Name:        AsString(First(data, "name", "eventName")),
		TypeID:      AsInt64(data["typeId"]),
		TypeName:    AsString(data["typeName"]),
		ShortName:   AsString(data["shortName"]),
		City:        city,
		Area:        area,
		Venue:       venue,
		Address:     address,
		StartMS:     startMS,
		EndMS:       endMS,
		DateRange:   dateRange,
		Place:       place,
		LogoURL:     ImageURL(First(data, "logoPic", "appLogoPic")),
		Description: PlainText(AsString(First(data, "description", "intro")), 180),
		DetailURL:   fmt.Sprintf("%s/#/ticket/detail?event=%d", protocol.CPBase, id),
	}
}

type TicketType struct {
	ID             int64  `json:"id"`
	Name           string `json:"name"`
	Price          int64  `json:"price"`
	PriceYuan      string `json:"priceYuan"`
	Description    string `json:"description"`
	Remainder      int    `json:"remainder"`
	PurchaseNum    int    `json:"purchaseNum"`
	LockNum        int    `json:"lockNum"`
	Limit          int    `json:"limit"`
	RemainingQuota *int   `json:"remainingQuota"`
	SellStartMS    int64  `json:"sellStartMs"`
	SellStartText  string `json:"sellStartText"`
	SellEndMS      int64  `json:"sellEndMs"`
	RealnameAuth   bool   `json:"realnameAuth"`
	Square         string `json:"square"`
	TicketMainID   int64  `json:"ticketMainId"`
	Enabled        int    `json:"enabled"`
	Label          string `json:"label"`
}

func TicketTypeFromAPI(data map[string]any) TicketType {
	id := AsInt64(First(data, "id", "ticketTypeId"))
	name := AsString(First(data, "ticketName", "name"))
	price := AsInt64(First(data, "ticketPrice", "price"))
	remainder := int(AsInt64(First(data, "remainderNum", "remainder")))
	purchaseNum := int(AsInt64(First(data, "purchaseNum", "purchaseLimit")))
	lockNum := int(AsInt64(First(data, "lockNum", "lock")))
	sellStartMS := ParseTimeMS(data["sellStartTime"])
	sellEndMS := ParseTimeMS(data["sellEndTime"])
	realname := AsBool(First(data, "realnameAuth", "realname"))
	square := AsString(First(data, "square", "day"))
	mainID := AsInt64(First(data, "ticketMainId", "mainId"))
	enabled := int(AsInt64(data["enabled"]))

	limit := 4
	if purchaseNum > 0 {
		limit = purchaseNum
		if limit < 1 {
			limit = 1
		}
		if limit > 4 {
			limit = 4
		}
	}
	var remainingQuota *int
	if purchaseNum > 0 {
		q := purchaseNum - lockNum
		if q < 0 {
			q = 0
		}
		remainingQuota = &q
	}

	priceYuan := FormatYuan(price)
	stockText := "售罄"
	if remainder > 0 {
		stockText = fmt.Sprintf("余票 %d", remainder)
	}
	labelParts := []string{name, "¥" + priceYuan, stockText}
	if name == "" {
		labelParts[0] = fmt.Sprintf("票档 %d", id)
	}
	if square != "" {
		labelParts = append(labelParts, square)
	}
	if realname {
		labelParts = append(labelParts, "需实名")
	}

	sellStartText := "未公布 / 即时"
	if sellStartMS > 0 {
		sellStartText = FormatTimeMS(sellStartMS, true)
	}

	return TicketType{
		ID:             id,
		Name:           name,
		Price:          price,
		PriceYuan:      priceYuan,
		Description:    AsString(First(data, "ticketDescription", "description")),
		Remainder:      remainder,
		PurchaseNum:    purchaseNum,
		LockNum:        lockNum,
		Limit:          limit,
		RemainingQuota: remainingQuota,
		SellStartMS:    sellStartMS,
		SellStartText:  sellStartText,
		SellEndMS:      sellEndMS,
		RealnameAuth:   realname,
		Square:         square,
		TicketMainID:   mainID,
		Enabled:        enabled,
		Label:          strings.Join(labelParts, "｜"),
	}
}

func (t TicketType) IsOnSale(nowMS int64) bool {
	if t.SellStartMS <= 0 {
		return true
	}
	if nowMS <= 0 {
		nowMS = time.Now().UnixMilli()
	}
	return t.SellStartMS <= nowMS
}

func FormatYuan(cents int64) string {
	s := fmt.Sprintf("%.2f", float64(cents)/100.0)
	s = strings.TrimRight(s, "0")
	s = strings.TrimRight(s, ".")
	return s
}

type TicketData struct {
	Event      EventInfo      `json:"event"`
	Tickets    []TicketType   `json:"tickets"`
	TicketMain map[string]any `json:"-"`
}

func (td TicketData) Find(ticketTypeID int64) (TicketType, bool) {
	for _, t := range td.Tickets {
		if t.ID == ticketTypeID {
			return t, true
		}
	}
	return TicketType{}, false
}

type Purchaser struct {
	ID       int64  `json:"id"`
	Realname string `json:"realname"`
	IDCard   string `json:"idcard"`
	Mobile   string `json:"mobile"`
	Label    string `json:"label"`
}

func PurchaserFromAPI(data map[string]any) Purchaser {
	id := AsInt64(First(data, "id", "purchaserId"))
	realname := AsString(First(data, "realname", "trueName", "name"))
	rawCard := AsString(First(data, "idcard", "idCard", "idcardNo"))
	rawMobile := AsString(First(data, "mobile", "phone"))

	maskedCard := ""
	if rawCard != "" {
		maskedCard = MaskIDCard(rawCard)
	}
	maskedMobile := ""
	if rawMobile != "" {
		maskedMobile = MaskPhone(rawMobile)
	}

	parts := []string{realname}
	if realname == "" {
		parts[0] = "未命名购票人"
	}
	if maskedCard != "" {
		parts = append(parts, maskedCard)
	}
	if maskedMobile != "" {
		parts = append(parts, maskedMobile)
	}

	return Purchaser{
		ID:       id,
		Realname: realname,
		IDCard:   maskedCard,
		Mobile:   maskedMobile,
		Label:    strings.Join(parts, " · "),
	}
}

type OrderReceipt struct {
	Channel    string         `json:"channel"`
	OrderID    int64          `json:"orderId"`
	PayPayload string         `json:"-"` // Payment material: never exposed to UI/logs
	Message    string         `json:"message"`
	Raw        map[string]any `json:"-"`
}

type RunConfig struct {
	EventID            int64   `json:"eventId"`
	TicketTypeID       int64   `json:"ticketTypeId"`
	TicketName         string  `json:"ticketName"`
	EventName          string  `json:"eventName"`
	Count              int     `json:"count"`
	PurchaserIDs       []int64 `json:"purchaserIds"`
	StartTime          string  `json:"startTime"`
	IntervalMS         int     `json:"intervalMs"`
	DurationMinutes    int     `json:"durationMinutes"`
	WarmupSeconds      int     `json:"warmupSeconds"`
	AdvanceMS          int     `json:"advanceMs"`
	SubmitAtStart      bool    `json:"submitAtStart"`
	BackoffOnRateLimit bool    `json:"backoffOnRateLimit"`
}

func (c RunConfig) Normalized() RunConfig {
	out := c
	if out.Count < 1 {
		out.Count = 1
	}
	if out.Count > 4 {
		out.Count = 4
	}
	if out.IntervalMS <= 0 {
		out.IntervalMS = protocol.DefaultIntervalMS
	}
	if out.IntervalMS < protocol.MinIntervalMS {
		out.IntervalMS = protocol.MinIntervalMS
	}
	if out.IntervalMS > protocol.MaxIntervalMS {
		out.IntervalMS = protocol.MaxIntervalMS
	}
	if out.DurationMinutes <= 0 {
		out.DurationMinutes = protocol.DefaultDurationMinutes
	}
	if out.DurationMinutes > protocol.MaxDurationMinutes {
		out.DurationMinutes = protocol.MaxDurationMinutes
	}
	if out.WarmupSeconds < 0 {
		out.WarmupSeconds = 0
	}
	if out.WarmupSeconds > protocol.MaxWarmupSeconds {
		out.WarmupSeconds = protocol.MaxWarmupSeconds
	}
	if out.AdvanceMS < 0 {
		out.AdvanceMS = 0
	}
	if out.AdvanceMS > protocol.MaxAdvanceMS {
		out.AdvanceMS = protocol.MaxAdvanceMS
	}
	seen := make(map[int64]struct{}, len(out.PurchaserIDs))
	cleaned := make([]int64, 0, len(out.PurchaserIDs))
	for _, pid := range out.PurchaserIDs {
		if pid <= 0 {
			continue
		}
		if _, ok := seen[pid]; ok {
			continue
		}
		seen[pid] = struct{}{}
		cleaned = append(cleaned, pid)
	}
	out.PurchaserIDs = cleaned
	out.StartTime = strings.TrimSpace(out.StartTime)
	return out
}

type RunResult struct {
	Success        bool          `json:"success"`
	State          string        `json:"state"`
	Message        string        `json:"message"`
	Order          *OrderReceipt `json:"order,omitempty"`
	OrderID        int64         `json:"orderId"`
	PaymentFile    string        `json:"paymentFile,omitempty"`
	ElapsedSeconds float64       `json:"elapsedSeconds"`
	Attempts       int           `json:"attempts"`
	Uncertain      bool          `json:"uncertain"`
	TicketTypeID   int64         `json:"ticketTypeId"`
	TicketName     string        `json:"ticketName"`
}

// Generic JSON map helpers

func First(m map[string]any, keys ...string) any {
	for _, k := range keys {
		if v, ok := m[k]; ok && v != nil {
			if s, isStr := v.(string); isStr && s == "" {
				continue
			}
			return v
		}
	}
	return nil
}

func AsString(v any) string {
	if v == nil {
		return ""
	}
	switch x := v.(type) {
	case string:
		return x
	case float64:
		if x == math.Trunc(x) {
			return strconv.FormatInt(int64(x), 10)
		}
		return strconv.FormatFloat(x, 'f', -1, 64)
	case int:
		return strconv.Itoa(x)
	case int64:
		return strconv.FormatInt(x, 10)
	case bool:
		return strconv.FormatBool(x)
	default:
		return fmt.Sprintf("%v", v)
	}
}

func AsInt64(v any) int64 {
	if v == nil {
		return 0
	}
	switch x := v.(type) {
	case int:
		return int64(x)
	case int64:
		return x
	case float64:
		return int64(x)
	case bool:
		if x {
			return 1
		}
		return 0
	case string:
		s := strings.TrimSpace(x)
		if s == "" {
			return 0
		}
		if i, err := strconv.ParseInt(s, 10, 64); err == nil {
			return i
		}
		if f, err := strconv.ParseFloat(s, 64); err == nil {
			return int64(f)
		}
		return 0
	default:
		return 0
	}
}

func AsBool(v any) bool {
	if v == nil {
		return false
	}
	switch x := v.(type) {
	case bool:
		return x
	case int:
		return x != 0
	case int64:
		return x != 0
	case float64:
		return x != 0
	case string:
		switch strings.ToLower(strings.TrimSpace(x)) {
		case "1", "true", "yes", "y", "on":
			return true
		default:
			return false
		}
	default:
		return false
	}
}
