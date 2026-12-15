package main

import (
	"os"
	"regexp"
	"strings"
	"syscall"
)

// On Windows the node runs in WSL 2 and its Linux disk is a growing .vhdx file
// with a virtual size of about 1 TB. The free space that really counts is the one
// of the Windows drive that holds the file. install-windows.ps1 writes the mount
// point of that drive (for example /mnt/c) into hostDiskFile.
const hostDiskFile = "/etc/epicwing-agent/host-disk"

var hostDiskPath = regexp.MustCompile(`^/mnt/[a-z]$`)

func readHostDisk(file string) string {
	raw, err := os.ReadFile(file)
	if err != nil {
		return ""
	}
	path := strings.TrimSpace(string(raw))
	if !hostDiskPath.MatchString(path) {
		return ""
	}
	return path
}

func freeMB(path string) (int64, bool) {
	var st syscall.Statfs_t
	if err := syscall.Statfs(path, &st); err != nil {
		return 0, false
	}
	return int64((uint64(st.Bavail) * uint64(st.Bsize)) >> 20), true
}

// capToHost shrinks the reported total so that the free space is never more than
// what the Windows drive has left. Used space stays as it is.
func capToHost(totalMB, usedMB, hostFreeMB int64) int64 {
	if hostFreeMB < 0 {
		return totalMB
	}
	if usedMB+hostFreeMB < totalMB {
		return usedMB + hostFreeMB
	}
	return totalMB
}

func hostCappedTotal(totalMB, usedMB int64) int64 {
	path := readHostDisk(hostDiskFile)
	if path == "" {
		return totalMB
	}
	free, ok := freeMB(path)
	if !ok {
		return totalMB
	}
	return capToHost(totalMB, usedMB, free)
}
