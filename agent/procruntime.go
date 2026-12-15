package main

// Runtimes of the process engine. Windows eggs name an image like
// "epicwing/windows:java21". The agent downloads that runtime once (Java from
// Adoptium, Node.js from nodejs.org, both checked against the published SHA-256)
// and puts it first in PATH of the server.

import (
	"archive/zip"
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"sync"
	"time"
)

const (
	procImagePrefix   = "epicwing/windows:"
	runtimeMaxBytes   = 512 << 20
	runtimeFetchLimit = 20 * time.Minute
)

var (
	runtimeTagRe  = regexp.MustCompile(`^(base|java(8|11|17|21|25)|node(18|20|22|24))$`)
	runtimeLocks  sync.Map // tag -> *sync.Mutex
	runtimeClient = &http.Client{Timeout: runtimeFetchLimit}
)

type procRuntime struct {
	Path []string
	Env  map[string]string
}

// runtimeTag returns the runtime of an image, "" when the image is not a process image.
func runtimeTag(image string) string {
	tag, ok := strings.CutPrefix(image, procImagePrefix)
	if !ok || !runtimeTagRe.MatchString(tag) {
		return ""
	}
	return tag
}

// resolveRuntime returns the PATH entries of an image's runtime. With pull it
// downloads a missing runtime, without it reports it as missing.
func (e *procEngine) resolveRuntime(ctx context.Context, image string, pull bool) (procRuntime, error) {
	tag := runtimeTag(image)
	if tag == "" {
		return procRuntime{}, fmt.Errorf("image %q cannot run on this node; Windows nodes use %s<runtime> images", image, procImagePrefix)
	}
	if tag == "base" {
		return procRuntime{}, nil
	}
	if runtime.GOOS != "windows" {
		// Tests on Linux use the tools of the system.
		return procRuntime{}, nil
	}
	lock, _ := runtimeLocks.LoadOrStore(tag, &sync.Mutex{})
	lock.(*sync.Mutex).Lock()
	defer lock.(*sync.Mutex).Unlock()

	dir := filepath.Join(e.runtimeDir, tag)
	if bin, ok := runtimeBin(dir); ok {
		return runtimeFor(tag, dir, bin), nil
	}
	if !pull {
		return procRuntime{}, fmt.Errorf("runtime %s is not installed", tag)
	}
	log.Printf("downloading runtime %s", tag)
	url, sum, err := runtimeSource(ctx, tag)
	if err != nil {
		return procRuntime{}, fmt.Errorf("finding runtime %s: %w", tag, err)
	}
	if err := fetchRuntime(ctx, url, sum, dir); err != nil {
		return procRuntime{}, fmt.Errorf("downloading runtime %s: %w", tag, err)
	}
	bin, ok := runtimeBin(dir)
	if !ok {
		return procRuntime{}, fmt.Errorf("runtime %s has an unexpected layout", tag)
	}
	return runtimeFor(tag, dir, bin), nil
}

func runtimeFor(tag, dir, bin string) procRuntime {
	rt := procRuntime{Path: []string{bin}, Env: map[string]string{}}
	if strings.HasPrefix(tag, "java") {
		rt.Env["JAVA_HOME"] = filepath.Dir(bin)
	}
	return rt
}

// runtimeBin finds the folder with the executables in an unpacked runtime. Java
// zips unpack to jdk-.../bin, Node.js to node-v.../ without a bin folder.
func runtimeBin(dir string) (string, bool) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return "", false
	}
	for _, entry := range entries {
		if !entry.IsDir() {
			continue
		}
		base := filepath.Join(dir, entry.Name())
		for _, candidate := range []string{filepath.Join(base, "bin"), base} {
			for _, exe := range []string{"java.exe", "node.exe"} {
				if _, err := os.Stat(filepath.Join(candidate, exe)); err == nil {
					return candidate, true
				}
			}
		}
	}
	return "", false
}

func getJSON(ctx context.Context, url string, v any) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return err
	}
	resp, err := runtimeClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("%s: %s", url, resp.Status)
	}
	return json.NewDecoder(io.LimitReader(resp.Body, 4<<20)).Decode(v)
}

// runtimeSource returns the download URL and SHA-256 of a runtime.
func runtimeSource(ctx context.Context, tag string) (string, string, error) {
	switch {
	case strings.HasPrefix(tag, "java"):
		version := strings.TrimPrefix(tag, "java")
		var assets []struct {
			Binary struct {
				Package struct {
					Link     string `json:"link"`
					Checksum string `json:"checksum"`
				} `json:"package"`
			} `json:"binary"`
		}
		// Java 8 has no JRE for every build, the JDK always exists. A JDK also has jcmd
		// and friends, which some plugins use.
		url := "https://api.adoptium.net/v3/assets/latest/" + version +
			"/hotspot?architecture=x64&image_type=jdk&os=windows&vendor=eclipse"
		if err := getJSON(ctx, url, &assets); err != nil {
			return "", "", err
		}
		for _, a := range assets {
			link := a.Binary.Package.Link
			if strings.HasSuffix(link, ".zip") && strings.HasPrefix(link, "https://") && len(a.Binary.Package.Checksum) == 64 {
				return link, a.Binary.Package.Checksum, nil
			}
		}
		return "", "", errors.New("no zip for Windows x64 found")
	case strings.HasPrefix(tag, "node"):
		base := "https://nodejs.org/dist/latest-v" + strings.TrimPrefix(tag, "node") + ".x/"
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, base+"SHASUMS256.txt", nil)
		if err != nil {
			return "", "", err
		}
		resp, err := runtimeClient.Do(req)
		if err != nil {
			return "", "", err
		}
		defer resp.Body.Close()
		if resp.StatusCode != http.StatusOK {
			return "", "", fmt.Errorf("SHASUMS256.txt: %s", resp.Status)
		}
		sc := bufio.NewScanner(io.LimitReader(resp.Body, 1<<20))
		for sc.Scan() {
			f := strings.Fields(sc.Text())
			if len(f) == 2 && strings.HasSuffix(f[1], "-win-x64.zip") && len(f[0]) == 64 {
				return base + f[1], f[0], nil
			}
		}
		return "", "", errors.New("no zip for Windows x64 found")
	}
	return "", "", fmt.Errorf("unknown runtime %s", tag)
}

// fetchRuntime downloads a zip, checks its hash and unpacks it into dir.
func fetchRuntime(ctx context.Context, url, sum, dir string) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return err
	}
	resp, err := runtimeClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("%s", resp.Status)
	}
	tmp, err := os.CreateTemp(filepath.Dir(dir), "runtime-*.zip")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	defer tmp.Close()
	h := sha256.New()
	n, err := io.Copy(io.MultiWriter(tmp, h), io.LimitReader(resp.Body, runtimeMaxBytes+1))
	if err != nil {
		return err
	}
	if n > runtimeMaxBytes {
		return errors.New("the download is too large")
	}
	if got := hex.EncodeToString(h.Sum(nil)); !strings.EqualFold(got, sum) {
		return fmt.Errorf("checksum mismatch (got %s, want %s)", got, sum)
	}
	staging := dir + ".new"
	_ = os.RemoveAll(staging)
	if err := unzipRuntime(tmp.Name(), staging); err != nil {
		_ = os.RemoveAll(staging)
		return err
	}
	_ = os.RemoveAll(dir)
	return os.Rename(staging, dir)
}

// unzipRuntime unpacks a zip. Names that would leave the target are refused.
func unzipRuntime(file, dir string) error {
	zr, err := zip.OpenReader(file)
	if err != nil {
		return err
	}
	defer zr.Close()
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return err
	}
	root, err := os.OpenRoot(dir)
	if err != nil {
		return err
	}
	defer root.Close()
	for _, f := range zr.File {
		name := strings.TrimPrefix(filepath.ToSlash(filepath.Clean("/"+f.Name)), "/")
		if name == "" || name == "." {
			continue
		}
		if f.FileInfo().IsDir() {
			if err := root.MkdirAll(name, 0o750); err != nil {
				return err
			}
			continue
		}
		if parent := filepath.ToSlash(filepath.Dir(name)); parent != "." {
			if err := root.MkdirAll(parent, 0o750); err != nil {
				return err
			}
		}
		if err := extractZipFile(root, f, name); err != nil {
			return err
		}
	}
	return nil
}

func extractZipFile(root *os.Root, f *zip.File, name string) error {
	rc, err := f.Open()
	if err != nil {
		return err
	}
	defer rc.Close()
	out, err := root.OpenFile(name, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o750)
	if err != nil {
		return err
	}
	if _, err := io.Copy(out, io.LimitReader(rc, runtimeMaxBytes)); err != nil {
		out.Close()
		return err
	}
	return out.Close()
}
