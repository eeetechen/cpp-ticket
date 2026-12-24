package store

import (
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"strings"

	"github.com/eeetechen/cpp-ticket/internal/models"
	"github.com/eeetechen/cpp-ticket/internal/notify"
	"github.com/eeetechen/cpp-ticket/internal/protocol"
)

const DataDirEnv = "CPP_TICKET_DATA_DIR"

var cookieNameRE = regexp.MustCompile(`^[A-Za-z0-9_\-]+$`)

// ResolveDataDir determines the local data directory (default ~/.cpp-ticket).
func ResolveDataDir() string {
	if raw := strings.TrimSpace(os.Getenv(DataDirEnv)); raw != "" {
		if abs, err := filepath.Abs(expandHome(raw)); err == nil {
			return abs
		}
		return raw
	}
	home, err := os.UserHomeDir()
	if err == nil && home != "" {
		cand := filepath.Join(home, ".cpp-ticket")
		if mkErr := os.MkdirAll(cand, 0o700); mkErr == nil {
			return cand
		}
	}
	fallback := filepath.Join(os.TempDir(), "cpp-ticket")
	_ = os.MkdirAll(fallback, 0o700)
	return fallback
}

func expandHome(path string) string {
	if strings.HasPrefix(path, "~/") {
		if home, err := os.UserHomeDir(); err == nil {
			return filepath.Join(home, path[2:])
		}
	}
	return path
}

// AtomicWriteJSON atomically writes JSON to disk, enforcing 0600 permissions when private is true.
func AtomicWriteJSON(target string, payload any, private bool) error {
	dir := filepath.Dir(target)
	dirPerm := os.FileMode(0o755)
	if private {
		dirPerm = 0o700
	}
	if err := os.MkdirAll(dir, dirPerm); err != nil {
		return err
	}
	raw, err := json.MarshalIndent(payload, "", "  ")
	if err != nil {
		return err
	}
	raw = append(raw, '\n')

	tmp, err := os.CreateTemp(dir, filepath.Base(target)+".*.tmp")
	if err != nil {
		return err
	}
	tmpName := tmp.Name()
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.Remove(tmpName)
		}
	}()

	if private {
		_ = tmp.Chmod(0o600)
	}
	if _, err := tmp.Write(raw); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	if private {
		_ = os.Chmod(tmpName, 0o600)
	}
	if err := os.Rename(tmpName, target); err != nil {
		return err
	}
	cleanup = false
	return nil
}

// Store persists credentials, device profile, notification config, settings, and payment handoff files.
type Store struct {
	Root string
}

func New(root string) *Store {
	if strings.TrimSpace(root) == "" {
		root = ResolveDataDir()
	}
	if abs, err := filepath.Abs(expandHome(root)); err == nil {
		root = abs
	}
	return &Store{Root: root}
}

func (s *Store) CredentialsPath() string  { return filepath.Join(s.Root, protocol.CredentialsFile) }
func (s *Store) SettingsPath() string     { return filepath.Join(s.Root, protocol.SettingsFile) }
func (s *Store) AppProfilePath() string   { return filepath.Join(s.Root, protocol.AppProfileFile) }
func (s *Store) NotificationPath() string { return filepath.Join(s.Root, protocol.NotificationFile) }
func (s *Store) PayDir() string           { return filepath.Join(s.Root, "pay") }

func (s *Store) LoadCredentials() models.Credentials {
	var c models.Credentials
	raw, err := os.ReadFile(s.CredentialsPath())
	if err != nil {
		return c
	}
	if err := json.Unmarshal(raw, &c); err != nil {
		return models.Credentials{}
	}
	if c.Cookies == nil {
		c.Cookies = map[string]string{}
	}
	if c.Token == "" {
		c.Token = c.Cookies["token"]
	}
	if c.Token != "" {
		c.Cookies["token"] = c.Token
	}
	return c
}

func (s *Store) SaveCredentials(c models.Credentials) error {
	c.Cookies = c.AuthCookies()
	return AtomicWriteJSON(s.CredentialsPath(), c, true)
}

func (s *Store) ClearCredentials() (models.Credentials, error) {
	empty := models.Credentials{Cookies: map[string]string{}}
	err := s.SaveCredentials(empty)
	return empty, err
}

func (s *Store) LoadAppProfile() protocol.AppDeviceProfile {
	raw, err := os.ReadFile(s.AppProfilePath())
	if err != nil {
		return protocol.DefaultAppDeviceProfile()
	}
	var p protocol.AppDeviceProfile
	if err := json.Unmarshal(raw, &p); err != nil {
		return protocol.DefaultAppDeviceProfile()
	}
	return p.Normalized()
}

func (s *Store) SaveAppProfile(p protocol.AppDeviceProfile) error {
	return AtomicWriteJSON(s.AppProfilePath(), p.Normalized(), true)
}

func (s *Store) LoadSettings() map[string]any {
	raw, err := os.ReadFile(s.SettingsPath())
	if err != nil {
		return map[string]any{}
	}
	var m map[string]any
	if err := json.Unmarshal(raw, &m); err != nil || m == nil {
		return map[string]any{}
	}
	return m
}

func (s *Store) SaveSettings(settings map[string]any) error {
	return AtomicWriteJSON(s.SettingsPath(), settings, false)
}

func (s *Store) LoadNotificationConfig() notify.Config {
	raw, err := os.ReadFile(s.NotificationPath())
	if err != nil {
		return notify.DefaultConfig()
	}
	var m map[string]any
	if err := json.Unmarshal(raw, &m); err != nil {
		return notify.DefaultConfig()
	}
	return notify.ConfigFromMap(m)
}

func (s *Store) SaveNotificationConfig(cfg notify.Config) error {
	return AtomicWriteJSON(s.NotificationPath(), cfg.Normalized().ToStorageMap(), true)
}

// ParseCookieString parses browser Cookie header text, Cookie-Editor JSON, or Netscape cookie.txt.
func ParseCookieString(cookieText string) map[string]string {
	cookies := map[string]string{}
	raw := strings.TrimSpace(cookieText)
	if raw == "" {
		return cookies
	}
	if strings.HasPrefix(raw, "{") || strings.HasPrefix(raw, "[") {
		var parsed any
		if err := json.Unmarshal([]byte(raw), &parsed); err == nil {
			return cookieItemsFromJSON(parsed)
		}
	}
	if len(raw) >= 7 && strings.EqualFold(raw[:7], "cookie:") {
		raw = raw[7:]
	}
	lines := strings.Split(strings.ReplaceAll(raw, "\r", "\n"), "\n")
	for _, line := range lines {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") || strings.HasPrefix(line, "Cookie:") {
			continue
		}
		if strings.Contains(line, "\t") {
			fields := strings.Split(line, "\t")
			if len(fields) >= 7 {
				name := strings.TrimSpace(fields[5])
				value := strings.TrimSpace(fields[6])
				if cookieNameRE.MatchString(name) {
					cookies[name] = value
				}
			}
			continue
		}
		for _, chunk := range strings.Split(line, ";") {
			idx := strings.Index(chunk, "=")
			if idx <= 0 {
				continue
			}
			name := strings.TrimSpace(chunk[:idx])
			if !cookieNameRE.MatchString(name) {
				continue
			}
			val := strings.TrimSpace(chunk[idx+1:])
			if len(val) >= 2 && val[0] == '"' && val[len(val)-1] == '"' {
				val = val[1 : len(val)-1]
			}
			cookies[name] = val
		}
	}
	if tok := strings.TrimSpace(cookies["token"]); tok != "" {
		cookies["token"] = tok
	}
	return cookies
}

func cookieItemsFromJSON(data any) map[string]string {
	out := map[string]string{}
	switch v := data.(type) {
	case map[string]any:
		if inner, ok := v["cookies"]; ok {
			switch inner.(type) {
			case []any, map[string]any:
				return cookieItemsFromJSON(inner)
			}
		}
		if nameVal, ok := v["name"]; ok {
			if valVal, ok2 := v["value"]; ok2 {
				name := models.AsString(nameVal)
				if cookieNameRE.MatchString(name) {
					out[name] = models.AsString(valVal)
				}
				return out
			}
		}
		for k, val := range v {
			if !cookieNameRE.MatchString(k) {
				continue
			}
			switch val.(type) {
			case string, float64, int, int64:
				out[k] = models.AsString(val)
			}
		}
	case []any:
		for _, item := range v {
			switch it := item.(type) {
			case map[string]any:
				for k, val := range cookieItemsFromJSON(it) {
					out[k] = val
				}
			case string:
				if strings.Contains(it, "=") {
					for k, val := range ParseCookieString(it) {
						out[k] = val
					}
				}
			}
		}
	}
	return out
}
