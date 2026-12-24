package protocol

import (
	"fmt"
	"net/http"
	"strings"
)

// AppDeviceProfile holds non-secret headers identifying the native iOS App build and device.
type AppDeviceProfile struct {
	AppVersion    string `json:"appVersion"`
	DeviceVersion string `json:"deviceVersion"`
	DeviceSpec    string `json:"deviceSpec"`
	MobileSource  string `json:"mobileSource"`
	EquipmentType string `json:"equipmentType"`
	AppHeader     string `json:"appHeader"`
	UserAgent     string `json:"userAgent"`
}

func DefaultAppDeviceProfile() AppDeviceProfile {
	return AppDeviceProfile{
		AppVersion:    NativeAppVersion,
		DeviceVersion: NativeDeviceVersion,
		DeviceSpec:    NativeDeviceSpec,
		MobileSource:  NativeMobileSource,
		EquipmentType: NativeEquipmentType,
		AppHeader:     NativeAppHeader,
		UserAgent:     NativeUserAgent,
	}
}

func cleanHeaderValue(value, fallback string) string {
	trimmed := strings.TrimSpace(value)
	if trimmed == "" || strings.ContainsAny(trimmed, "\r\n\x00") {
		return fallback
	}
	return trimmed
}

func (p AppDeviceProfile) Normalized() AppDeviceProfile {
	appVer := cleanHeaderValue(p.AppVersion, NativeAppVersion)
	devVer := cleanHeaderValue(p.DeviceVersion, NativeDeviceVersion)
	defaultUA := fmt.Sprintf("CPP/%s (iPhone; iOS %s; Scale/3.00)", appVer, devVer)
	return AppDeviceProfile{
		AppVersion:    appVer,
		DeviceVersion: devVer,
		DeviceSpec:    cleanHeaderValue(p.DeviceSpec, NativeDeviceSpec),
		MobileSource:  cleanHeaderValue(p.MobileSource, NativeMobileSource),
		EquipmentType: cleanHeaderValue(p.EquipmentType, NativeEquipmentType),
		AppHeader:     cleanHeaderValue(p.AppHeader, NativeAppHeader),
		UserAgent:     cleanHeaderValue(p.UserAgent, defaultUA),
	}
}

// ApplyHeaders sets the exact non-secret headers used by the native iOS App.
func (p AppDeviceProfile) ApplyHeaders(h http.Header, contentType string) {
	n := p.Normalized()
	h.Set("Accept", "*/*")
	h.Set("Accept-Language", "zh-Hans-CN;q=1")
	h.Set("Accept-Encoding", "gzip, deflate, br")
	h.Set("Connection", "keep-alive")
	h["appVersion"] = []string{n.AppVersion}
	h["deviceVersion"] = []string{n.DeviceVersion}
	h["deviceSpec"] = []string{n.DeviceSpec}
	h["mobileSource"] = []string{n.MobileSource}
	h["equipmentType"] = []string{n.EquipmentType}
	h["appHeader"] = []string{n.AppHeader}
	h.Set("User-Agent", n.UserAgent)
	if contentType != "" {
		if strings.HasPrefix(strings.ToLower(contentType), "application/json") {
			h.Set("Content-Type", AppJSONContentType)
		} else {
			h.Set("Content-Type", contentType)
		}
	}
}
