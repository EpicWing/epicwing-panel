//go:build windows

package main

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

var baseEnvKeys = []string{
	"SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "PATH", "TEMP", "TMP",
	"ProgramData", "ProgramFiles", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS",
	"ALLUSERSPROFILE", "APPDATA", "LOCALAPPDATA", "USERPROFILE",
}

const consoleNewline = "\n"

const createNoWindow = 0x08000000

func shellCommand(line string) *exec.Cmd {
	comspec := os.Getenv("ComSpec")
	if comspec == "" {
		comspec = filepath.Join(os.Getenv("SystemRoot"), "System32", "cmd.exe")
	}
	cmd := exec.Command(comspec)
	// cmd.exe has its own quoting rules: /s /c "..." runs the line as it is.
	cmd.SysProcAttr = &syscall.SysProcAttr{CmdLine: `"` + comspec + `" /d /s /c "` + line + `"`}
	return cmd
}

func installCommand(ctx context.Context, entrypoint, script string) (*exec.Cmd, error) {
	switch strings.ToLower(filepath.Base(entrypoint)) {
	case "powershell", "powershell.exe":
		return exec.CommandContext(ctx, "powershell.exe", "-NoProfile", "-NonInteractive",
			"-ExecutionPolicy", "Bypass", "-File", script), nil
	case "pwsh", "pwsh.exe":
		return exec.CommandContext(ctx, "pwsh.exe", "-NoProfile", "-NonInteractive",
			"-ExecutionPolicy", "Bypass", "-File", script), nil
	case "cmd", "cmd.exe":
		return exec.CommandContext(ctx, "cmd.exe", "/d", "/c", script), nil
	}
	return nil, fmt.Errorf("the install script needs %s, which Windows nodes do not have; use a Windows egg", entrypoint)
}

func prepareProcess(cmd *exec.Cmd) {
	if cmd.SysProcAttr == nil {
		cmd.SysProcAttr = &syscall.SysProcAttr{}
	}
	cmd.SysProcAttr.CreationFlags |= createNoWindow
	cmd.SysProcAttr.HideWindow = true
}

// interruptProcess: a service has no console to send Ctrl+C to, so servers end
// through their stop command or are ended at once.
func interruptProcess(*os.Process) bool { return false }

type procLimits interface {
	kill()
	close()
	cpuTime() time.Duration
	memory() int64
}

type jobLimits struct {
	job windows.Handle
}

type jobCPURate struct {
	ControlFlags uint32
	CPURate      uint32
}

const (
	jobCPURateEnable  = 0x1
	jobCPURateHardCap = 0x4
)

type jobAccounting struct {
	TotalUserTime             int64
	TotalKernelTime           int64
	ThisPeriodTotalUserTime   int64
	ThisPeriodTotalKernelTime int64
	TotalPageFaultCount       uint32
	TotalProcesses            uint32
	ActiveProcesses           uint32
	TotalTerminatedProcesses  uint32
}

type processMemoryCounters struct {
	CB                         uint32
	PageFaultCount             uint32
	PeakWorkingSetSize         uintptr
	WorkingSetSize             uintptr
	QuotaPeakPagedPoolUsage    uintptr
	QuotaPagedPoolUsage        uintptr
	QuotaPeakNonPagedPoolUsage uintptr
	QuotaNonPagedPoolUsage     uintptr
	PagefileUsage              uintptr
	PeakPagefileUsage          uintptr
}

var procGetProcessMemoryInfo = kernel32.NewProc("K32GetProcessMemoryInfo")

// applyLimits puts the process into a job object: memory and CPU limits for the
// whole tree, and the tree ends when the agent ends.
func applyLimits(p *os.Process, memoryMB int, cpus float64) (procLimits, error) {
	job, err := windows.CreateJobObject(nil, nil)
	if err != nil {
		return nil, err
	}
	ok := false
	defer func() {
		if !ok {
			windows.CloseHandle(job)
		}
	}()
	var info windows.JOBOBJECT_EXTENDED_LIMIT_INFORMATION
	info.BasicLimitInformation.LimitFlags = windows.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
	if memoryMB > 0 {
		info.BasicLimitInformation.LimitFlags |= windows.JOB_OBJECT_LIMIT_JOB_MEMORY
		info.JobMemoryLimit = uintptr(memoryMB) << 20
	}
	if _, err := windows.SetInformationJobObject(job, windows.JobObjectExtendedLimitInformation,
		uintptr(unsafe.Pointer(&info)), uint32(unsafe.Sizeof(info))); err != nil {
		return nil, fmt.Errorf("memory limit: %w", err)
	}
	if cpus > 0 {
		// The rate is in 1/100 percent of all cores.
		rate := uint32(cpus / float64(max(1, runtime.NumCPU())) * 10000)
		rate = min(max(rate, 1), 10000)
		cr := jobCPURate{ControlFlags: jobCPURateEnable | jobCPURateHardCap, CPURate: rate}
		if _, err := windows.SetInformationJobObject(job, windows.JobObjectCpuRateControlInformation,
			uintptr(unsafe.Pointer(&cr)), uint32(unsafe.Sizeof(cr))); err != nil {
			return nil, fmt.Errorf("cpu limit: %w", err)
		}
	}
	h, err := windows.OpenProcess(windows.PROCESS_SET_QUOTA|windows.PROCESS_TERMINATE, false, uint32(p.Pid))
	if err != nil {
		return nil, err
	}
	defer windows.CloseHandle(h)
	if err := windows.AssignProcessToJobObject(job, h); err != nil {
		return nil, err
	}
	ok = true
	return &jobLimits{job: job}, nil
}

func (j *jobLimits) kill() { _ = windows.TerminateJobObject(j.job, 1) }

func (j *jobLimits) close() { _ = windows.CloseHandle(j.job) }

func (j *jobLimits) cpuTime() time.Duration {
	var acc jobAccounting
	if err := windows.QueryInformationJobObject(j.job, windows.JobObjectBasicAccountingInformation,
		uintptr(unsafe.Pointer(&acc)), uint32(unsafe.Sizeof(acc)), nil); err != nil {
		return 0
	}
	// 100 ns units.
	return time.Duration(acc.TotalUserTime+acc.TotalKernelTime) * 100
}

// memory is the private memory of all processes in the job.
func (j *jobLimits) memory() int64 {
	const maxPids = 256
	buf := make([]uintptr, 2+maxPids)
	if err := windows.QueryInformationJobObject(j.job, windows.JobObjectBasicProcessIdList,
		uintptr(unsafe.Pointer(&buf[0])), uint32(len(buf))*uint32(unsafe.Sizeof(buf[0])), nil); err != nil {
		return 0
	}
	count := int(uint32(buf[1]))
	var total int64
	for i := 0; i < count && i < maxPids; i++ {
		h, err := windows.OpenProcess(windows.PROCESS_QUERY_LIMITED_INFORMATION, false, uint32(buf[2+i]))
		if err != nil {
			continue
		}
		var pmc processMemoryCounters
		pmc.CB = uint32(unsafe.Sizeof(pmc))
		r, _, _ := procGetProcessMemoryInfo.Call(uintptr(h), uintptr(unsafe.Pointer(&pmc)), uintptr(pmc.CB))
		if r != 0 {
			total += int64(pmc.PagefileUsage)
		}
		windows.CloseHandle(h)
	}
	return total
}
