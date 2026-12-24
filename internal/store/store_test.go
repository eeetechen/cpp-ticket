package store

import (
	"os"
	"testing"

	"github.com/eeetechen/cpp-ticket/internal/models"
	"github.com/eeetechen/cpp-ticket/internal/notify"
)

func TestStorePrivatePermissionsAndRoundTrip(t *testing.T) {
	dir := t.TempDir()
	st := New(dir)

	creds := models.Credentials{
		Token:    `"tok-secret"`,
		Account:  "13800138000",
		UserID:   42,
		Nickname: "测试用户",
		Cookies:  map[string]string{"token": `"tok-secret"`, "JSESSIONID": "sid"},
		Verified: true,
	}
	if err := st.SaveCredentials(creds); err != nil {
		t.Fatalf("SaveCredentials error: %v", err)
	}
	info, err := os.Stat(st.CredentialsPath())
	if err != nil {
		t.Fatalf("stat credentials: %v", err)
	}
	if perm := info.Mode().Perm(); perm != 0o600 {
		t.Fatalf("expected 0600 permissions, got %o", perm)
	}

	loaded := st.LoadCredentials()
	if !loaded.IsLoggedIn() || loaded.UserID != 42 || loaded.Token != `"tok-secret"` {
		t.Fatalf("unexpected loaded credentials: %+v", loaded)
	}

	ncfg := notify.DefaultConfig()
	ncfg.NtfyURL = "https://ntfy.sh/private-topic"
	ncfg.NtfyPassword = "secret"
	if err := st.SaveNotificationConfig(ncfg); err != nil {
		t.Fatalf("SaveNotificationConfig error: %v", err)
	}
	ninfo, err := os.Stat(st.NotificationPath())
	if err != nil {
		t.Fatalf("stat notifications: %v", err)
	}
	if perm := ninfo.Mode().Perm(); perm != 0o600 {
		t.Fatalf("expected 0600 notification permissions, got %o", perm)
	}
	nloaded := st.LoadNotificationConfig()
	if nloaded.NtfyURL != "https://ntfy.sh/private-topic" || nloaded.NtfyPassword != "secret" {
		t.Fatalf("unexpected loaded notify config: %+v", nloaded)
	}
}

func TestParseCookieString(t *testing.T) {
	c1 := ParseCookieString(`Cookie: token="abc+def=="; JSESSIONID=sid-1`)
	if c1["token"] != "abc+def==" || c1["JSESSIONID"] != "sid-1" {
		t.Fatalf("unexpected header cookies: %+v", c1)
	}
	c2 := ParseCookieString(`[{"name":"token","value":"tok2"},{"name":"JSESSIONID","value":"sid2"}]`)
	if c2["token"] != "tok2" || c2["JSESSIONID"] != "sid2" {
		t.Fatalf("unexpected JSON cookies: %+v", c2)
	}
}
