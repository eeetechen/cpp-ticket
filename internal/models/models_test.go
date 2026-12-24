package models

import (
	"testing"
)

func TestParseAndFormatTimeMS(t *testing.T) {
	ms, err := ParseStartTime("2026-12-24 20:00:00.850")
	if err != nil {
		t.Fatalf("ParseStartTime failed: %v", err)
	}
	if got := FormatTimeMS(ms, true); got != "2026-12-24 20:00:00.850" {
		t.Fatalf("FormatTimeMS got %q", got)
	}

	msSlash, err := ParseStartTime("2026/12/24 20:00:00.005")
	if err != nil {
		t.Fatalf("ParseStartTime slash failed: %v", err)
	}
	if got := FormatTimeMS(msSlash, true); got != "2026-12-24 20:00:00.005" {
		t.Fatalf("FormatTimeMS slash got %q", got)
	}

	// Seconds epoch automatically promoted to ms
	if got := ParseTimeMS(1798113600); got != 1798113600000 {
		t.Fatalf("expected 1798113600000, got %d", got)
	}
}

func TestParseEventID(t *testing.T) {
	cases := map[string]int64{
		"7454": 7454,
		"https://cp.allcpp.cn/#/ticket/detail?event=7454":                 7454,
		"https://www.allcpp.cn/allcpp/event/eventMain.do?eventMainId=888": 888,
		"https://cp.allcpp.cn/ticket/12345":                               12345,
	}
	for input, want := range cases {
		got, err := ParseEventID(input)
		if err != nil || got != want {
			t.Fatalf("ParseEventID(%q) = (%d, %v), want %d", input, got, err, want)
		}
	}
	if _, err := ParseEventID("not-an-event"); err == nil {
		t.Fatal("expected error for invalid input")
	}
}

func TestMaskingHelpers(t *testing.T) {
	if got := MaskPhone("13800138000"); got != "138****8000" {
		t.Fatalf("MaskPhone got %q", got)
	}
	if got := MaskIDCard("31010119990101123X"); got != "310***********123X" {
		t.Fatalf("MaskIDCard got %q", got)
	}
}
