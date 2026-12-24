package protocol

import "time"

const (
	AppName    = "CPP抢票助手"
	AppVersion = "2.0.0-go"

	// Native iOS App protocol headers (iOS App 3.27.8)
	NativeAppVersion    = "3.27.8"
	NativeDeviceVersion = "27.0.1"
	NativeDeviceSpec    = "iOS"
	NativeMobileSource  = "iOS"
	NativeEquipmentType = "0"
	NativeAppHeader     = "mobile"
	NativeUserAgent     = "CPP/3.27.8 (iPhone; iOS 27.0.1; Scale/3.00)"

	// Native App order endpoint and signing constants
	AppOrderPath       = "/api/ticket/pay/ali.do"
	AppSignPrefix      = "cpp2C0T2y5u0m7a2d9l"
	AppSignSuffix      = "mKSEDLushKSIJSISHMNFEDNSUYQEAVJSfwp"
	AppNonceAlphabet   = "ABCDEFGHJKMNPQRSTWXYZ"
	AppNonceLength     = 5
	AppEventDetailPath = "/api/event/getEventMainDetail.do"
	AppEventParam      = "eventmainid"
	AppJSONContentType = "application/json"

	// AllCPP API bases and official URLs
	WebBase        = "https://www.allcpp.cn"
	UserBase       = "https://user.allcpp.cn"
	CPBase         = "https://cp.allcpp.cn"
	LoginURL       = CPBase + "/#/login/main"
	UserTicketsURL = CPBase + "/#/user/tickets"

	// Local storage file names (compatible with existing ~/.cpp-ticket/)
	CredentialsFile    = "credentials.json"
	SettingsFile       = "settings.json"
	AppProfileFile     = "app_profile.json"
	NotificationFile   = "notifications.json"
	DefaultHTTPTimeout = 12 * time.Second
	DefaultDialTimeout = 5 * time.Second

	// Runner defaults and bounds
	DefaultIntervalMS      = 300
	MinIntervalMS          = 50
	MaxIntervalMS          = 5000
	DefaultDurationMinutes = 20
	MaxDurationMinutes     = 120
	DefaultWarmupSeconds   = 10
	MaxWarmupSeconds       = 300
	DefaultAdvanceMS       = 0
	MaxAdvanceMS           = 500
)

var (
	BlockedMessageHints = []string{
		"请完成人机校验",
		"人机校验",
		"安全验证",
		"滑块",
	}

	AuthMessageHints = []string{
		"请先登录",
		"未登录",
		"登录已过期",
		"重新登录",
		"请登录",
	}

	SoldOutHints = []string{
		"库存不足",
		"余票不足",
		"已售罄",
		"售罄",
		"无票",
		"已抢光",
		"已售完",
	}

	NotStartedHints = []string{
		"未开始",
		"未开售",
		"尚未开售",
		"还未开售",
		"开票时间未到",
		"尚未开票",
		"不在售卖时间",
		"不在售票时间",
	}

	LimitHints = []string{
		"限购",
		"购买上限",
		"超过购买",
		"已购买",
		"已经购买",
		"达到上限",
		"重复",
		"订单已存在",
	}

	// CongestionHints represent AllCPP gateway traffic shedding ("通道拥挤").
	// Per user requirement, congestion MUST NOT trigger exponential backoff;
	// requests keep running at the configured custom interval.
	CongestionHints = []string{
		"通道拥挤",
		"拥挤",
	}

	RateLimitHints = []string{
		"频繁",
		"操作过快",
		"稍后再试",
		"请求过多",
	}

	TerminalMessageHints = []string{
		"活动已结束",
		"不支持购买",
		"不支持该票",
		"不支持此票",
		"不支持退",
		"参数错误",
		"实名信息",
		"观演人",
		"黑名单",
		"账号异常",
		"账号被",
	}
)
