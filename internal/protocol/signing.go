package protocol

import (
	"crypto/md5"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"math/big"
	"strings"
	"time"
)

// SignedAppRequest contains the signed timestamp, nonce, and MD5 signature
// required by POST /api/ticket/pay/ali.do.
type SignedAppRequest struct {
	Nonce     string
	Timestamp int64
	Signature string
}

// MakeAppNonce generates a cryptographically random nonce using AllCPP's iOS alphabet.
func MakeAppNonce(length int) (string, error) {
	if length <= 0 {
		return "", errors.New("nonce length must be positive")
	}
	alphabetLen := big.NewInt(int64(len(AppNonceAlphabet)))
	out := make([]byte, length)
	for i := 0; i < length; i++ {
		idx, err := rand.Int(rand.Reader, alphabetLen)
		if err != nil {
			return "", fmt.Errorf("generate nonce: %w", err)
		}
		out[i] = AppNonceAlphabet[idx.Int64()]
	}
	return string(out), nil
}

// SignAppTicket computes md5(upper(reverse(prefix + timestamp_ms + nonce + ticket_type_id + suffix))).
func SignAppTicket(ticketTypeID string, timestampMS int64, nonce string) (string, error) {
	if timestampMS < 10_000_000_000 {
		return "", errors.New("app order timestamps must be in milliseconds")
	}
	if nonce == "" {
		return "", errors.New("app order signature requires a non-empty nonce")
	}
	raw := fmt.Sprintf("%s%d%s%s%s", AppSignPrefix, timestampMS, nonce, ticketTypeID, AppSignSuffix)
	runes := []rune(raw)
	for i, j := 0, len(runes)-1; i < j; i, j = i+1, j-1 {
		runes[i], runes[j] = runes[j], runes[i]
	}
	upper := strings.ToUpper(string(runes))
	sum := md5.Sum([]byte(upper))
	return hex.EncodeToString(sum[:]), nil
}

// SignAppTicketNow creates a freshly signed native App order request.
// If timestampMS <= 0, the current local Unix millisecond clock is used.
func SignAppTicketNow(ticketTypeID int64, timestampMS int64) (SignedAppRequest, error) {
	nonce, err := MakeAppNonce(AppNonceLength)
	if err != nil {
		return SignedAppRequest{}, err
	}
	if timestampMS <= 0 {
		timestampMS = time.Now().UnixMilli()
	}
	sig, err := SignAppTicket(fmt.Sprintf("%d", ticketTypeID), timestampMS, nonce)
	if err != nil {
		return SignedAppRequest{}, err
	}
	return SignedAppRequest{
		Nonce:     nonce,
		Timestamp: timestampMS,
		Signature: sig,
	}, nil
}
