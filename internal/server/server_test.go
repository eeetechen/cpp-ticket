package server

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"testing/fstest"
	"time"

	"github.com/eeetechen/cpp-ticket/internal/models"
	"github.com/eeetechen/cpp-ticket/internal/store"
)

func TestServerBootstrapNotificationsAndNoHarRoute(t *testing.T) {
	st := store.New(t.TempDir())
	staticFS := fstest.MapFS{
		"index.html": {Data: []byte("<!doctype html><html><body>CPP Vue App</body></html>")},
	}
	srv := New(st, staticFS)
	handler := srv.Handler()

	// 1. Embedded SPA serves index.html
	req := httptest.NewRequest(http.MethodGet, "/", nil)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "CPP Vue App") {
		t.Fatalf("expected embedded index.html, got %d %q", rec.Code, rec.Body.String())
	}

	// 2. HAR import route MUST NOT exist
	req = httptest.NewRequest(http.MethodPost, "/api/auth/har", nil)
	rec = httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	if rec.Code != http.StatusNotFound {
		t.Fatalf("expected 404 for removed HAR route, got %d", rec.Code)
	}

	// 3. Bootstrap returns limits, account status, notifications, run snapshot
	req = httptest.NewRequest(http.MethodGet, "/api/bootstrap", nil)
	rec = httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("bootstrap failed: %d", rec.Code)
	}
	var boot map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &boot); err != nil {
		t.Fatalf("decode bootstrap: %v", err)
	}
	if !models.AsBool(boot["ok"]) {
		t.Fatalf("unexpected bootstrap payload: %+v", boot)
	}

	// 4. Save valid ntfy notification config
	payload := `{"local_enabled":false,"sound":true,"events":["success","uncertain"],"ntfy_url":"https://ntfy.sh/my-topic","ntfy_username":"u","ntfy_password":"p"}`
	req = httptest.NewRequest(http.MethodPut, "/api/notifications", bytes.NewBufferString(payload))
	rec = httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("save notifications failed: %d %s", rec.Code, rec.Body.String())
	}
	loaded := st.LoadNotificationConfig()
	if loaded.NtfyURL != "https://ntfy.sh/my-topic" || loaded.LocalEnabled {
		t.Fatalf("unexpected saved notify config: %+v", loaded)
	}
}

func TestServeGracefulShutdownWithActiveSSE(t *testing.T) {
	st := store.New(t.TempDir())
	staticFS := fstest.MapFS{
		"index.html": {Data: []byte("<!doctype html><html><body>OK</body></html>")},
	}
	srv := New(st, staticFS)
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen: %v", err)
	}
	addr := ln.Addr().String()

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	doneCh := make(chan error, 1)
	go func() {
		doneCh <- Serve(ctx, ln, srv.Handler())
	}()

	// Open an active SSE stream (mimics an open browser tab).
	resp, err := http.Get("http://" + addr + "/api/run/stream")
	if err != nil {
		t.Fatalf("connect SSE: %v", err)
	}
	defer resp.Body.Close()

	reader := bufio.NewReader(resp.Body)
	line, err := reader.ReadString('\n')
	if err != nil || !strings.HasPrefix(line, "data: ") {
		t.Fatalf("expected initial SSE data frame, got %q err=%v", line, err)
	}

	// Simulate Ctrl+C while the SSE client is still connected.
	cancel()

	select {
	case err := <-doneCh:
		if err != nil {
			t.Fatalf("expected nil error on shutdown with active SSE, got %v", err)
		}
	case <-time.After(2 * time.Second):
		t.Fatalf("server did not shut down promptly with active SSE connection")
	}
}
