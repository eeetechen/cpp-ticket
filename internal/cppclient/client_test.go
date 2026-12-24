package cppclient

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/andybalholm/brotli"

	"github.com/eeetechen/cpp-ticket/internal/models"
	"github.com/eeetechen/cpp-ticket/internal/protocol"
)

func TestPurchaseCongestionVsUncertainAndBrotli(t *testing.T) {
	mode := "congestion403"
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != protocol.AppOrderPath {
			http.NotFound(w, r)
			return
		}
		if r.Header.Get("Content-Type") != protocol.AppJSONContentType {
			t.Errorf("unexpected Content-Type: %q", r.Header.Get("Content-Type"))
		}
		if r.Header.Get("Cookie") == "" {
			t.Errorf("expected Cookie header")
		}
		switch mode {
		case "congestion403":
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusForbidden)
			_, _ = w.Write([]byte(`{"isSuccess":false,"message":"通道拥挤，请稍后再试。"}`))
		case "server500":
			w.WriteHeader(http.StatusInternalServerError)
			_, _ = w.Write([]byte(`{"message":"gateway timeout"}`))
		case "success_br":
			var buf bytes.Buffer
			bw := brotli.NewWriter(&buf)
			_ = json.NewEncoder(bw).Encode(map[string]any{
				"isSuccess": true,
				"message":   "ok",
				"result": map[string]any{
					"orderId":   9001,
					"orderInfo": "alipay_secret_payload",
				},
			})
			_ = bw.Close()
			w.Header().Set("Content-Encoding", "br")
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write(buf.Bytes())
		}
	}))
	defer srv.Close()

	creds := models.Credentials{
		Token:   `"native+tok=="`,
		Cookies: map[string]string{"token": `"native+tok=="`, "JSESSIONID": "sid"},
	}
	client := NewClient(creds, protocol.DefaultAppDeviceProfile(), nil)
	client.SetBases(srv.URL, srv.URL)

	// 1. HTTP 403 "通道拥挤" -> ErrKindCongestion (NOT uncertain, NOT rate limit)
	_, _, err := client.Purchase(context.Background(), 6525, 1, []int64{11})
	ce, ok := AsCppError(err)
	if !ok || ce.Kind != ErrKindCongestion || ce.Uncertain {
		t.Fatalf("expected ErrKindCongestion non-uncertain, got %+v (err=%v)", ce, err)
	}

	// 2. HTTP 500 -> Uncertain network error so runner stops immediately
	mode = "server500"
	_, _, err = client.Purchase(context.Background(), 6525, 1, []int64{11})
	ce, ok = AsCppError(err)
	if !ok || !ce.Uncertain {
		t.Fatalf("expected uncertain error on 500, got %+v (err=%v)", ce, err)
	}

	// 3. Brotli-compressed success response
	mode = "success_br"
	receipt, rtt, err := client.Purchase(context.Background(), 6525, 1, []int64{11})
	if err != nil {
		t.Fatalf("expected success, got %v", err)
	}
	if receipt.OrderID != 9001 || receipt.PayPayload != "alipay_secret_payload" || rtt <= 0 {
		t.Fatalf("unexpected receipt/rtt: %+v, %v", receipt, rtt)
	}
}

func TestNativeSMSAuthFlow(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/event/getRecommendEventMain.do":
			http.SetCookie(w, &http.Cookie{Name: "JALKSJFJASKDFJKALSJDFLJSF", Value: "dev1", Path: "/"})
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte(`{"result":[]}`))
		case "/api/checkAccount/phone":
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte(`true`))
		case "/api/code/phone":
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte(`SUCCESS:提交成功！`))
		case "/api/login/phone/code":
			http.SetCookie(w, &http.Cookie{Name: "JSESSIONID", Value: "sid-abc", Path: "/"})
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte(`{"token":"raw+tok/=="}`))
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	auth := NewAuthClient(protocol.DefaultAppDeviceProfile())
	auth.WebBase = srv.URL
	auth.UserBase = srv.URL

	if err := auth.Bootstrap(context.Background()); err != nil {
		t.Fatalf("Bootstrap error: %v", err)
	}
	exists, err := auth.CheckPhone(context.Background(), "13800138000", "86")
	if err != nil || !exists {
		t.Fatalf("CheckPhone got (%v, %v)", exists, err)
	}
	msg, err := auth.SendSMSCode(context.Background(), "13800138000", "86")
	if err != nil || msg == "" {
		t.Fatalf("SendSMSCode got (%q, %v)", msg, err)
	}
	creds, err := auth.LoginWithCode(context.Background(), "13800138000", "123456", "86")
	if err != nil {
		t.Fatalf("LoginWithCode error: %v", err)
	}
	if creds.Token != `"raw+tok/=="` || creds.Cookies["JSESSIONID"] != "sid-abc" {
		t.Fatalf("unexpected credentials: %+v", creds)
	}
}
