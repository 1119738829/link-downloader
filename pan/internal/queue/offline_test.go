package queue

import (
	"context"
	"encoding/json"
	"io"
	"net"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	"pandl/internal/config"
	"pandl/internal/engine"
)

type disconnected struct {
	offline       atomic.Bool
	first, second atomic.Int32
}

func (r *disconnected) Resolve(ctx context.Context, raw json.RawMessage, refresh bool) (*engine.Source, error) {
	if strings.Contains(string(raw), "second") {
		r.second.Add(1)
	} else {
		r.first.Add(1)
	}
	if r.offline.Load() {
		return nil, &net.OpError{Op: "dial", Net: "tcp", Err: syscall.ENETUNREACH}
	}
	return &engine.Source{Size: 4, Open: func(_ context.Context, off, end int64) (io.ReadCloser, error) {
		return io.NopCloser(strings.NewReader("demo"[off:end])), nil
	}}, nil
}

func TestOfflineHoldsQueue(t *testing.T) {
	dl := t.TempDir()
	m := newManager(t, t.TempDir(), dl, newRecorder(), func(c *config.Settings) { c.MaxConcurrent = 1; c.MaxAutoRetries = 1 })
	defer m.Close()
	r := &disconnected{}
	r.offline.Store(true)
	m.Register("fake", r)
	mine := filepath.Join(dl, "mine.txt")
	if err := os.WriteFile(mine, []byte("mine"), 0600); err != nil {
		t.Fatal(err)
	}
	ids := []string{}
	for _, name := range []string{"first", "second"} {
		v, err := m.Add(AddRequest{Provider: "fake", Name: name + ".bin", Size: 4, Source: json.RawMessage(`"` + name + `"`)})
		if err != nil {
			t.Fatal(err)
		}
		ids = append(ids, v.ID)
	}
	waitFor(t, "第一次连接", func() bool { return r.first.Load() > 0 })
	time.Sleep(300 * time.Millisecond)
	m.mu.Lock()
	retry, s := m.tasks[ids[0]].AutoRetries, m.tasks[ids[0]].Status
	m.mu.Unlock()
	if s == StatusFailed || retry != 0 || r.second.Load() != 0 {
		t.Fatalf("无网络却消耗重试或启动下一条：%s retries=%d next=%d", s, retry, r.second.Load())
	}
	r.offline.Store(false)
	for _, id := range ids {
		waitFor(t, "自动恢复", func() bool { return status(m, id) == StatusCompleted })
		v, _ := m.Get(id)
		if b, _ := os.ReadFile(v.FilePath); string(b) != "demo" {
			t.Fatalf("数据不完整 %q", b)
		}
	}
	if b, _ := os.ReadFile(mine); string(b) != "mine" {
		t.Fatal("无关文件变化")
	}
}

type lostStream struct {
	started   atomic.Bool
	resumedAt atomic.Int64
}
type lostReader struct{}

func (lostReader) Read([]byte) (int, error) { return 0, syscall.ENETDOWN }
func (r *lostStream) Resolve(_ context.Context, _ json.RawMessage, _ bool) (*engine.Source, error) {
	return &engine.Source{Size: 4, Open: func(_ context.Context, off, end int64) (io.ReadCloser, error) {
		if !r.started.Swap(true) {
			return io.NopCloser(io.MultiReader(strings.NewReader("de"), lostReader{})), nil
		}
		r.resumedAt.Store(off)
		return io.NopCloser(strings.NewReader("demo"[off:end])), nil
	}}, nil
}

func TestOfflineKeepsWrittenData(t *testing.T) {
	dl := t.TempDir()
	m := newManager(t, t.TempDir(), dl, newRecorder(), func(c *config.Settings) { c.ConnsPerTask = 1 })
	defer m.Close()
	r := &lostStream{}
	m.Register("fake", r)
	other := filepath.Join(dl, "same.bin.pandl")
	if err := os.WriteFile(other, []byte("other"), 0600); err != nil {
		t.Fatal(err)
	}
	v, err := m.Add(AddRequest{Provider: "fake", Name: "same.bin", Size: 4, Source: json.RawMessage(`{}`)})
	if err != nil {
		t.Fatal(err)
	}
	waitFor(t, "前两个字节", func() bool {
		p, _ := m.Get(v.ID)
		return strings.Contains(p.Phase, "重新连接") || p.Status == StatusCompleted || p.Status == StatusFailed
	})
	if err = m.Pause(v.ID); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "暂停后能继续", func() bool { return status(m, v.ID) != StatusRunning })
	p, _ := m.Get(v.ID)
	if p.Status != StatusPaused || p.Downloaded != 2 {
		t.Fatalf("断网不能丢进度 %+v", p)
	}
	if err = m.Resume(v.ID); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "恢复完成", func() bool { return status(m, v.ID) == StatusCompleted })
	p, _ = m.Get(v.ID)
	if b, _ := os.ReadFile(p.FilePath); string(b) != "demo" || r.resumedAt.Load() != 2 {
		t.Fatal("未从断点继续")
	}
	if b, _ := os.ReadFile(other); string(b) != "other" {
		t.Fatal("不应动别的任务的临时文件")
	}
}
