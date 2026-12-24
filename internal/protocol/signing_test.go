package protocol

import (
	"crypto/md5"
	"encoding/hex"
	"strings"
	"testing"
)

func TestSignAppTicketMatchesReferenceVector(t *testing.T) {
	ts := int64(1798113600000)
	nonce := "ABCDE"
	ticketID := "6525"

	got, err := SignAppTicket(ticketID, ts, nonce)
	if err != nil {
		t.Fatalf("SignAppTicket error: %v", err)
	}

	raw := AppSignPrefix + "1798113600000" + nonce + ticketID + AppSignSuffix
	runes := []rune(raw)
	for i, j := 0, len(runes)-1; i < j; i, j = i+1, j-1 {
		runes[i], runes[j] = runes[j], runes[i]
	}
	sum := md5.Sum([]byte(strings.ToUpper(string(runes))))
	want := hex.EncodeToString(sum[:])

	if got != want {
		t.Fatalf("signature mismatch: got %q, want %q", got, want)
	}
}

func TestSignAppTicketRejectsSecondsOrEmptyNonce(t *testing.T) {
	if _, err := SignAppTicket("6525", 1798113600, "ABCDE"); err == nil {
		t.Fatal("expected error for 10-digit seconds timestamp")
	}
	if _, err := SignAppTicket("6525", 1798113600000, ""); err == nil {
		t.Fatal("expected error for empty nonce")
	}
}

func TestMakeAppNonceAlphabetAndLength(t *testing.T) {
	nonce, err := MakeAppNonce(AppNonceLength)
	if err != nil {
		t.Fatalf("MakeAppNonce error: %v", err)
	}
	if len(nonce) != AppNonceLength {
		t.Fatalf("unexpected nonce len: %d", len(nonce))
	}
	for _, r := range nonce {
		if !strings.ContainsRune(AppNonceAlphabet, r) {
			t.Fatalf("nonce char %q outside alphabet", r)
		}
	}
}
