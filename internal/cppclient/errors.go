package cppclient

import "errors"

type ErrorKind string

const (
	ErrKindAPI        ErrorKind = "api"
	ErrKindAuth       ErrorKind = "auth"
	ErrKindChallenge  ErrorKind = "challenge"
	ErrKindCongestion ErrorKind = "congestion" // "通道拥挤" — NEVER backoff; keep custom interval
	ErrKindRateLimit  ErrorKind = "rate_limit" // HTTP 429 / "频繁" / "操作过快"
	ErrKindSoldOut    ErrorKind = "sold_out"
	ErrKindNotStarted ErrorKind = "not_started"
	ErrKindLimit      ErrorKind = "limit"
	ErrKindNetwork    ErrorKind = "network"
	ErrKindProtocol   ErrorKind = "protocol"
)

// CppError is a structured error returned by AllCPP API interactions.
type CppError struct {
	Kind      ErrorKind
	Message   string
	Code      string
	Uncertain bool
	Cause     error
}

func (e *CppError) Error() string {
	if e == nil {
		return ""
	}
	return e.Message
}

func (e *CppError) Unwrap() error {
	if e == nil {
		return nil
	}
	return e.Cause
}

func newErr(kind ErrorKind, message string) *CppError {
	return &CppError{Kind: kind, Message: message}
}

func newUncertainErr(kind ErrorKind, message string, cause error) *CppError {
	return &CppError{Kind: kind, Message: message, Uncertain: true, Cause: cause}
}

func AsCppError(err error) (*CppError, bool) {
	var ce *CppError
	if errors.As(err, &ce) {
		return ce, true
	}
	return nil, false
}
