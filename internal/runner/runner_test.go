package runner

import (
	"context"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/eeetechen/cpp-ticket/internal/cppclient"
	"github.com/eeetechen/cpp-ticket/internal/models"
	"github.com/eeetechen/cpp-ticket/internal/store"
)

type fakeClient struct {
	mu           sync.Mutex
	creds        models.Credentials
	tickets      []models.TicketType
	purchaseFn   func(attempt int, ticketID int64, count int, pids []int64) (models.OrderReceipt, error)
	attemptTimes []time.Time
	attempts     int
}

func (f *fakeClient) Credentials() models.Credentials               { return f.creds }
func (f *fakeClient) Now() time.Time                                { return time.Now() }
func (f *fakeClient) ClockInfo() (string, time.Duration, time.Duration) { return "ntp", 0, 12 * time.Millisecond }
func (f *fakeClient) SyncTime(bool) string                          { return "ntp" }
func (f *fakeClient) SyncUser(context.Context) (models.Credentials, error) {
	return f.creds, nil
}
func (f *fakeClient) GetTicketData(_ context.Context, eventID int64) (models.TicketData, time.Duration, error) {
	return models.TicketData{
		Event:   models.EventInfo{ID: eventID, Name: "COMICUP 33"},
		Tickets: f.tickets,
	}, 20 * time.Millisecond, nil
}
func (f *fakeClient) Purchase(_ context.Context, ticketID int64, count int, pids []int64) (models.OrderReceipt, time.Duration, error) {
	f.mu.Lock()
	f.attempts++
	n := f.attempts
	f.attemptTimes = append(f.attemptTimes, time.Now())
	fn := f.purchaseFn
	f.mu.Unlock()
	r, err := fn(n, ticketID, count, pids)
	return r, 15 * time.Millisecond, err
}

func TestCongestionDoesNotBackoffAndKeepsCustomInterval(t *testing.T) {
	st := store.New(t.TempDir())
	fc := &fakeClient{
		creds: models.Credentials{
			Token:         `"tok"`,
			Cookies:       map[string]string{"token": `"tok"`},
			UserID:        42,
			Nickname:      "tester",
			AccountStatus: 1,
			Verified:      true,
		},
		tickets: []models.TicketType{
			{ID: 6525, Name: "DAY1 普通票", Price: 10800, PriceYuan: "108", Remainder: 10, RealnameAuth: true},
		},
		purchaseFn: func(attempt int, _ int64, _ int, _ []int64) (models.OrderReceipt, error) {
			if attempt <= 4 {
				return models.OrderReceipt{}, &cppclient.CppError{
					Kind:    cppclient.ErrKindCongestion,
					Message: "通道拥挤，请稍后再试。",
				}
			}
			return models.OrderReceipt{Channel: "alipay", OrderID: 999, PayPayload: "order-secret"}, nil
		},
	}

	var logs []string
	cfg := models.RunConfig{
		EventID:         7454,
		TicketTypeID:    6525,
		TicketName:      "DAY1 普通票",
		Count:           1,
		PurchaserIDs:    []int64{11},
		IntervalMS:      60,
		DurationMinutes: 1,
		SubmitAtStart:   true,
	}
	tr := NewTicketRunner(cfg, fc, st, func(s string) { logs = append(logs, s) }, nil, nil)
	started := time.Now()
	res := tr.Run(context.Background())
	elapsed := time.Since(started)

	if !res.Success || res.OrderID != 999 || res.Attempts != 5 {
		t.Fatalf("unexpected run result: %+v", res)
	}
	// If exponential backoff (2s+4s+8s+16s = 30s) had occurred, elapsed would be > 2 seconds!
	// With custom 60ms interval across 4 retries, total elapsed must be well under 1 second.
	if elapsed > 1200*time.Millisecond {
		t.Fatalf("congestion unexpectedly backed off! elapsed=%v", elapsed)
	}
	joined := strings.Join(logs, "\n")
	if strings.Contains(joined, "退避") && !strings.Contains(joined, "不退避") {
		t.Fatalf("unexpected backoff log: %s", joined)
	}
	if res.PaymentFile == "" {
		t.Fatal("expected private payment file to be created")
	}
	info, err := os.Stat(res.PaymentFile)
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("expected 0600 payment file, err=%v, perm=%v", err, info.Mode().Perm())
	}
}

func TestUncertainErrorStopsImmediatelyWithoutRetry(t *testing.T) {
	st := store.New(t.TempDir())
	fc := &fakeClient{
		creds: models.Credentials{
			Token:         `"tok"`,
			Cookies:       map[string]string{"token": `"tok"`},
			UserID:        42,
			AccountStatus: 1,
			Verified:      true,
		},
		tickets: []models.TicketType{
			{ID: 6525, Name: "DAY1 普通票", Price: 10800, PriceYuan: "108", Remainder: 10},
		},
		purchaseFn: func(_ int, _ int64, _ int, _ []int64) (models.OrderReceipt, error) {
			return models.OrderReceipt{}, &cppclient.CppError{
				Kind:      cppclient.ErrKindNetwork,
				Message:   "读取 AllCPP 响应超时",
				Uncertain: true,
			}
		},
	}

	cfg := models.RunConfig{
		EventID:         7454,
		TicketTypeID:    6525,
		Count:           1,
		IntervalMS:      50,
		DurationMinutes: 1,
		SubmitAtStart:   true,
	}
	tr := NewTicketRunner(cfg, fc, st, nil, nil, nil)
	res := tr.Run(context.Background())
	if res.Success || res.State != "uncertain" || !res.Uncertain || res.Attempts != 1 {
		t.Fatalf("expected immediate uncertain stop after 1 attempt, got %+v", res)
	}
}

func TestRunManagerConcurrentMultiTicketIndependentAssignments(t *testing.T) {
	st := store.New(t.TempDir())
	var mu sync.Mutex
	seen := map[int64]struct {
		count int
		pids  []int64
	}{}

	factory := func() ClientAPI {
		return &fakeClient{
			creds: models.Credentials{
				Token:         `"tok"`,
				Cookies:       map[string]string{"token": `"tok"`},
				UserID:        42,
				AccountStatus: 1,
				Verified:      true,
			},
			tickets: []models.TicketType{
				{ID: 6525, Name: "DAY1 普通票", Price: 10800, PriceYuan: "108", Remainder: 10, RealnameAuth: true},
				{ID: 6526, Name: "DAY2 普通票", Price: 10800, PriceYuan: "108", Remainder: 10, RealnameAuth: true},
			},
			purchaseFn: func(_ int, tid int64, count int, pids []int64) (models.OrderReceipt, error) {
				mu.Lock()
				seen[tid] = struct {
					count int
					pids  []int64
				}{count: count, pids: append([]int64(nil), pids...)}
				mu.Unlock()
				return models.OrderReceipt{Channel: "alipay", OrderID: tid + 1000}, nil
			},
		}
	}

	mgr := NewRunManager(st, nil)
	err := mgr.StartMany([]models.RunConfig{
		{EventID: 7454, TicketTypeID: 6525, TicketName: "DAY1 普通票", Count: 2, PurchaserIDs: []int64{11, 12}, IntervalMS: 50, SubmitAtStart: true},
		{EventID: 7454, TicketTypeID: 6526, TicketName: "DAY2 普通票", Count: 1, PurchaserIDs: []int64{11}, IntervalMS: 50, SubmitAtStart: true},
	}, factory)
	if err != nil {
		t.Fatalf("StartMany error: %v", err)
	}

	deadline := time.Now().Add(3 * time.Second)
	for mgr.IsRunning() && time.Now().Before(deadline) {
		time.Sleep(15 * time.Millisecond)
	}
	snap := mgr.Snapshot()
	if snap.State != "success" || len(snap.Tasks) != 2 {
		t.Fatalf("unexpected final snapshot: %+v", snap)
	}
	if seen[6525].count != 2 || len(seen[6525].pids) != 2 {
		t.Fatalf("unexpected DAY1 assignment: %+v", seen[6525])
	}
	if seen[6526].count != 1 || len(seen[6526].pids) != 1 || seen[6526].pids[0] != 11 {
		t.Fatalf("unexpected DAY2 assignment: %+v", seen[6526])
	}
}
