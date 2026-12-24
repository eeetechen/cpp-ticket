package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"net"
	"os"
	"os/exec"
	"os/signal"
	"runtime"
	"syscall"
	"time"

	"github.com/eeetechen/cpp-ticket/internal/protocol"
	"github.com/eeetechen/cpp-ticket/internal/server"
	"github.com/eeetechen/cpp-ticket/internal/store"
	"github.com/eeetechen/cpp-ticket/web"
)

func main() {
	host := flag.String("host", "127.0.0.1", "HTTP listen host")
	port := flag.Int("port", 17880, "HTTP listen port")
	noBrowser := flag.Bool("no-browser", false, "Do not automatically open the browser")
	dataDir := flag.String("data-dir", "", "Override local private data directory (default ~/.cpp-ticket)")
	showVersion := flag.Bool("version", false, "Print version and exit")
	flag.Parse()

	if *showVersion {
		fmt.Printf("%s %s (Go %s %s/%s)\n", protocol.AppName, protocol.AppVersion, runtime.Version(), runtime.GOOS, runtime.GOARCH)
		return
	}

	st := store.New(*dataDir)
	distFS, err := web.DistFS()
	if err != nil {
		log.Fatalf("load embedded frontend: %v", err)
	}
	srv := server.New(st, distFS)

	addr := fmt.Sprintf("%s:%d", *host, *port)
	// Fail fast with a friendly message if the port is already occupied.
	ln, err := net.Listen("tcp", addr)
	if err != nil {
		log.Fatalf("无法监听 %s（可能已有旧进程占用该端口，请先关闭旧进程或使用 --port 指定其他端口）：%v", addr, err)
	}

	urlStr := fmt.Sprintf("http://%s", addr)
	log.Printf("%s v%s（Go + Vue 单文件版）已启动：%s", protocol.AppName, protocol.AppVersion, urlStr)
	log.Printf("本地私有数据目录：%s（权限 0600，按 Ctrl+C 退出）", st.Root)

	if !*noBrowser {
		go func() {
			time.Sleep(350 * time.Millisecond)
			openBrowser(urlStr)
		}()
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	go func() {
		<-ctx.Done()
		srv.Runner.Stop()
	}()

	if err := server.Serve(ctx, ln, srv.Handler()); err != nil {
		log.Fatalf("服务异常退出：%v", err)
	}
	log.Printf("服务已安全退出")
}

func openBrowser(urlStr string) {
	var cmd *exec.Cmd
	switch runtime.GOOS {
	case "darwin":
		cmd = exec.Command("open", urlStr)
	case "windows":
		cmd = exec.Command("rundll32", "url.dll,FileProtocolHandler", urlStr)
	default:
		cmd = exec.Command("xdg-open", urlStr)
	}
	_ = cmd.Start()
}
