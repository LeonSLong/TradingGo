// tdxapi —— 通达信服务器协议行情服务（基于 github.com/injoyai/tdx）
//
// 用途：本机通达信客户端（tqcenter）拿不到的数据（分钟K线、分笔成交、板块、
// 全市场统计等），从这里走服务器协议直接取，作为"数据补充 + 交叉验证"通道。
//
// 启动：tdxapi.exe  （默认监听 127.0.0.1:8001，可用环境变量 TDXAPI_ADDR 覆盖）
package main

import (
	"log"
	"os"

	"github.com/injoyai/tdx"
	"github.com/injoyai/tdx/extend/httpserver"
)

func main() {
	addr := "127.0.0.1:8001"
	if v := os.Getenv("TDXAPI_ADDR"); v != "" {
		addr = v
	}

	opts := []httpserver.Option{
		httpserver.WithAddr(addr),
		httpserver.WithPoolSize(2),
	}
	// 扩展行情（期货/港股/外盘）：设 TDXAPI_EXHQ=1 才启用，连不上不影响主服务
	if os.Getenv("TDXAPI_EXHQ") == "1" {
		opts = append(opts, httpserver.WithExHqHosts(tdx.ExHosts...))
	}

	s, err := httpserver.Default(opts...)
	if err != nil {
		log.Fatalf("启动失败: %v", err)
	}
	log.Println("tdxapi 已启动: http://" + addr)
	if err := s.Run(); err != nil {
		log.Fatalf("服务退出: %v", err)
	}
}