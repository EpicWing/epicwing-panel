//go:build windows

package main

import (
	"context"
	"io"
	"log"
	"os"
	"path/filepath"
	"time"

	"golang.org/x/sys/windows/svc"
)

const (
	defaultDataDir = `C:\ProgramData\EpicWing\servers`
	defaultRuntime = "process"
	serviceName    = "EpicWingAgent"
)

var defaultConfigPath = filepath.Join(os.Getenv("ProgramData"), "EpicWing", "agent", "config.json")

// runAsService runs the agent under the Windows service manager when it was started
// by it. From a console it returns false and the agent runs in the foreground.
func runAsService(cfgPath string) (bool, error) {
	isService, err := svc.IsWindowsService()
	if err != nil || !isService {
		return false, err
	}
	logFile := filepath.Join(filepath.Dir(cfgPath), "agent.log")
	if f, err := openRotatingLog(logFile); err == nil {
		log.SetOutput(f)
	}
	return true, svc.Run(serviceName, &agentService{cfgPath: cfgPath})
}

type agentService struct{ cfgPath string }

func (s *agentService) Execute(_ []string, req <-chan svc.ChangeRequest, status chan<- svc.Status) (bool, uint32) {
	status <- svc.Status{State: svc.StartPending}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() { done <- runAgent(ctx, s.cfgPath) }()
	status <- svc.Status{State: svc.Running, Accepts: svc.AcceptStop | svc.AcceptShutdown}
	for {
		select {
		case err := <-done:
			cancel()
			if err != nil {
				log.Printf("agent stopped: %v", err)
				return false, 1
			}
			return false, 0
		case r := <-req:
			switch r.Cmd {
			case svc.Interrogate:
				status <- r.CurrentStatus
			case svc.Stop, svc.Shutdown:
				status <- svc.Status{State: svc.StopPending}
				cancel()
				select {
				case <-done:
				case <-time.After(20 * time.Second):
				}
				return false, 0
			}
		}
	}
}

// openRotatingLog keeps one old log next to the current one, so the file never grows
// without limit.
func openRotatingLog(file string) (io.Writer, error) {
	if info, err := os.Stat(file); err == nil && info.Size() > 10<<20 {
		_ = os.Rename(file, file+".old")
	}
	return os.OpenFile(file, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
}
