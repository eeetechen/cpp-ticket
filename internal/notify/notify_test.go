package notify

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestNtfyDeliveryAndValidation(t *testing.T) {
	cfg := DefaultConfig()
	cfg.NtfyURL = "not-a-url"
	if issues := cfg.ValidationIssues(); len(issues) == 0 {
		t.Fatal("expected validation issue for invalid ntfy URL")
	}

	var gotAuth, gotTitle, gotBody string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotAuth = r.Header.Get("Authorization")
		gotTitle = r.Header.Get("Title")
		b, _ := io.ReadAll(r.Body)
		gotBody = string(b)
		w.WriteHeader(http.StatusOK)
	}))
	defer srv.Close()

	cfg = DefaultConfig()
	cfg.LocalEnabled = false
	cfg.NtfyURL = srv.URL + "/my-topic"
	cfg.NtfyUsername = "alice"
	cfg.NtfyPassword = "secret"
	cfg.BackoffSeconds = 0

	if issues := cfg.ValidationIssues(); len(issues) != 0 {
		t.Fatalf("unexpected issues: %v", issues)
	}
	if summary := cfg.ChannelSummary(); summary != "ntfy" {
		t.Fatalf("unexpected summary: %q", summary)
	}

	notifier := NewNotifier(cfg, nil)
	notifier.Sleep = func(time.Duration) {}
	results := notifier.NotifyState(context.Background(), "success")
	if len(results) != 1 || !results[0].OK {
		t.Fatalf("expected 1 ok result, got %+v", results)
	}
	if !strings.HasPrefix(gotAuth, "Basic ") {
		t.Fatalf("expected Basic auth header, got %q", gotAuth)
	}
	if !strings.HasPrefix(gotTitle, "=?UTF-8?B?") {
		t.Fatalf("expected RFC2047 UTF-8 Title header, got %q", gotTitle)
	}
	if !strings.Contains(gotBody, "官方 CPP App") {
		t.Fatalf("unexpected body: %q", gotBody)
	}
}
