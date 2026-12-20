//go:build windows

package main

import (
	"os"
	"unsafe"

	"golang.org/x/sys/windows"
)

// systemDiskPath is where the node reports its disk size from: the drive that
// holds the data folder.
var systemDiskPath = os.Getenv("SystemDrive") + `\`

// rootRename renames inside a root. os.Root keeps both names inside it; Windows
// replaces an existing target file.
func rootRename(root *os.Root, from, to string) error {
	return root.Rename(from, to)
}

// bkOwner has no meaning on Windows: files belong to the service account.
func bkOwner(os.FileInfo) (int, int, bool) { return 0, 0, false }

// restoreOwner does nothing: Windows has no Unix owners, the files belong to the agent.
func restoreOwner(string, int, int) error { return nil }

func diskFree(path string) (total, free uint64, err error) {
	p, err := windows.UTF16PtrFromString(path)
	if err != nil {
		return 0, 0, err
	}
	var avail uint64
	if err := windows.GetDiskFreeSpaceEx(p, &avail, &total, &free); err != nil {
		return 0, 0, err
	}
	return total, avail, nil
}

func freeMB(path string) (int64, bool) {
	_, free, err := diskFree(path)
	if err != nil {
		return 0, false
	}
	return int64(free >> 20), true
}

func diskUsage(path string) (totalMB, usedMB int64, err error) {
	total, free, err := diskFree(path)
	if err != nil {
		return 0, 0, err
	}
	return int64(total >> 20), int64((total - free) >> 20), nil
}

var (
	kernel32           = windows.NewLazySystemDLL("kernel32.dll")
	procGetSystemTimes = kernel32.NewProc("GetSystemTimes")
	procGlobalMemory   = kernel32.NewProc("GlobalMemoryStatusEx")
)

func fileTime(ft windows.Filetime) uint64 {
	return uint64(ft.HighDateTime)<<32 | uint64(ft.LowDateTime)
}

// readCPU returns idle and total time of all cores. Kernel time includes idle time.
func readCPU() (idle, total uint64, err error) {
	var i, k, u windows.Filetime
	r, _, e := procGetSystemTimes.Call(
		uintptr(unsafe.Pointer(&i)), uintptr(unsafe.Pointer(&k)), uintptr(unsafe.Pointer(&u)))
	if r == 0 {
		return 0, 0, e
	}
	return fileTime(i), fileTime(k) + fileTime(u), nil
}

type memoryStatusEx struct {
	Length               uint32
	MemoryLoad           uint32
	TotalPhys            uint64
	AvailPhys            uint64
	TotalPageFile        uint64
	AvailPageFile        uint64
	TotalVirtual         uint64
	AvailVirtual         uint64
	AvailExtendedVirtual uint64
}

func readMeminfo() (totalKB, availKB uint64, err error) {
	var m memoryStatusEx
	m.Length = uint32(unsafe.Sizeof(m))
	r, _, e := procGlobalMemory.Call(uintptr(unsafe.Pointer(&m)))
	if r == 0 {
		return 0, 0, e
	}
	return m.TotalPhys / 1024, m.AvailPhys / 1024, nil
}
