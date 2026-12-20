//go:build !windows

package main

import (
	"bufio"
	"errors"
	"os"
	"path"
	"syscall"
)

// rootRename renames inside a root. Both parent folders are opened through the
// root (symlinks cannot leave it) and renameat works on those handles. The last
// name is never followed, an existing target is replaced.
// systemDiskPath is where the node reports its disk size from.
const systemDiskPath = "/"

func rootRename(root *os.Root, from, to string) error {
	oldDir, oldName := path.Split(from)
	newDir, newName := path.Split(to)
	if oldName == "" || newName == "" {
		return errors.New("invalid path")
	}
	od, err := openDirIn(root, oldDir)
	if err != nil {
		return err
	}
	defer od.Close()
	nd, err := openDirIn(root, newDir)
	if err != nil {
		return err
	}
	defer nd.Close()
	return syscall.Renameat(int(od.Fd()), oldName, int(nd.Fd()), newName)
}

func bkOwner(fi os.FileInfo) (int, int, bool) {
	if st, ok := fi.Sys().(*syscall.Stat_t); ok {
		return int(st.Uid), int(st.Gid), true
	}
	return 0, 0, false
}

// restoreOwner gives a restored file its owner from the archive. Without the right
// to do so (agent not root), the file keeps the agent's user.
func restoreOwner(path string, uid, gid int) error {
	if err := os.Lchown(path, uid, gid); err != nil && !errors.Is(err, syscall.EPERM) {
		return err
	}
	return nil
}

func freeMB(path string) (int64, bool) {
	var st syscall.Statfs_t
	if err := syscall.Statfs(path, &st); err != nil {
		return 0, false
	}
	return int64((uint64(st.Bavail) * uint64(st.Bsize)) >> 20), true
}

func diskUsage(path string) (totalMB, usedMB int64, err error) {
	var st syscall.Statfs_t
	if err := syscall.Statfs(path, &st); err != nil {
		return 0, 0, err
	}
	bs := uint64(st.Bsize)
	total := uint64(st.Blocks) * bs
	used := (uint64(st.Blocks) - uint64(st.Bfree)) * bs
	return int64(total >> 20), int64(used >> 20), nil
}

func readCPU() (idle, total uint64, err error) {
	f, err := os.Open("/proc/stat")
	if err != nil {
		return 0, 0, err
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	if !sc.Scan() {
		return 0, 0, errors.New("/proc/stat is empty")
	}
	return parseCPULine(sc.Text())
}

func readMeminfo() (totalKB, availKB uint64, err error) {
	f, err := os.Open("/proc/meminfo")
	if err != nil {
		return 0, 0, err
	}
	defer f.Close()
	return parseMeminfo(f)
}

const (
	defaultDataDir = "/var/lib/epicwing/servers"
	defaultRuntime = "docker"
)

// runAsService is only used on Windows.
func runAsService(string) (bool, error) { return false, nil }

const defaultConfigPath = "/etc/epicwing-agent/config.json"
