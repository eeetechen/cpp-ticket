package cppclient

import (
	"encoding/binary"
	"errors"
	"net"
	"time"
)

const ntpEpochDelta = 2208988800

// NTPSample holds the measured clock offset and round-trip latency from SNTP.
type NTPSample struct {
	Offset time.Duration
	RTT    time.Duration
	Host   string
}

// ParseNTPPacket computes the clock offset using standard 4-timestamp SNTP math:
// offset = ((T2 - T1) + (T3 - T4)) / 2, which cancels symmetric network delay.
func ParseNTPPacket(packet []byte, t1, t4 time.Time) (NTPSample, error) {
	if len(packet) < 48 {
		return NTPSample{}, errors.New("NTP 响应过短")
	}
	mode := packet[0] & 0x7
	stratum := packet[1]
	if mode != 4 || stratum == 0 {
		return NTPSample{}, errors.New("NTP 服务器未给出有效时间")
	}
	t2 := decodeNTPTime(packet[32:40])
	t3 := decodeNTPTime(packet[40:48])
	if t3.IsZero() {
		return NTPSample{}, errors.New("NTP 响应缺少发送时间戳")
	}
	if t2.IsZero() {
		t2 = t3
	}
	rtt := t4.Sub(t1) - t3.Sub(t2)
	if rtt < 0 {
		rtt = t4.Sub(t1)
	}
	offset := (t2.Sub(t1) + t3.Sub(t4)) / 2
	if offset > 7*24*time.Hour || offset < -7*24*time.Hour {
		return NTPSample{}, errors.New("NTP 时间偏差异常")
	}
	return NTPSample{Offset: offset, RTT: rtt}, nil
}

func decodeNTPTime(b []byte) time.Time {
	sec := binary.BigEndian.Uint32(b[0:4])
	frac := binary.BigEndian.Uint32(b[4:8])
	if sec < ntpEpochDelta {
		return time.Time{}
	}
	unixSec := int64(sec) - ntpEpochDelta
	nsec := (int64(frac) * 1e9) >> 32
	return time.Unix(unixSec, nsec)
}

// QueryNTPMultiSample probes Chinese and global NTP pools multiple times and returns
// the sample with the lowest RTT to minimize asymmetric jitter.
func QueryNTPMultiSample(hosts []string, samplesPerHost int, timeout time.Duration) (NTPSample, error) {
	if len(hosts) == 0 {
		hosts = []string{"ntp5.aliyun.com", "ntp.aliyun.com", "time.cloudflare.com"}
	}
	if samplesPerHost <= 0 {
		samplesPerHost = 3
	}
	if timeout <= 0 {
		timeout = 800 * time.Millisecond
	}

	var best NTPSample
	haveBest := false
	req := make([]byte, 48)
	req[0] = 0x1b // LI=0, VN=3, Mode=3 (client)

	for _, host := range hosts {
		conn, err := net.DialTimeout("udp", net.JoinHostPort(host, "123"), timeout)
		if err != nil {
			continue
		}
		buf := make([]byte, 48)
		hostOK := false
		for i := 0; i < samplesPerHost; i++ {
			_ = conn.SetDeadline(time.Now().Add(timeout))
			t1 := time.Now()
			if _, err := conn.Write(req); err != nil {
				break
			}
			n, err := conn.Read(buf)
			t4 := time.Now()
			if err != nil || n < 48 {
				continue
			}
			sample, err := ParseNTPPacket(buf[:n], t1, t4)
			if err != nil {
				continue
			}
			sample.Host = host
			hostOK = true
			if !haveBest || sample.RTT < best.RTT {
				best = sample
				haveBest = true
			}
		}
		_ = conn.Close()
		if hostOK && best.RTT < 60*time.Millisecond {
			// Already got a clean low-latency local NTP sample.
			break
		}
	}
	if !haveBest {
		return NTPSample{}, errors.New("所有 NTP 服务器均不可达")
	}
	return best, nil
}
