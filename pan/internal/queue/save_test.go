package queue

import (
	"context"
	"encoding/json"
	"os"
	"pandl/internal/engine"
	"pandl/internal/fsutil"
	"path/filepath"
	"testing"
	"time"
)

type finishingDrive struct{ *blockedCleanup }

func (finishingDrive) Resolve(context.Context, json.RawMessage, bool) (*engine.Source, error) {
	return &engine.Source{Size: 3, Fetch: func(_ context.Context, path string, _ func(engine.FetchProgress)) error {
		return os.WriteFile(path, []byte("new"), 0600)
	}}, nil
}
func TestSaveBeforeFinish(t *testing.T) {
	dir := t.TempDir()
	m, err := New(Options{DataDir: t.TempDir(), Defaults: defaultsFor(dir)})
	if err != nil {
		t.Fatal(err)
	}
	defer m.Close()
	r := finishingDrive{&blockedCleanup{started: make(chan struct{}), release: make(chan struct{}), swept: make(chan []json.RawMessage, 1)}}
	defer close(r.release)
	m.Register("xfer", r)
	m.Start()
	if err := os.WriteFile(filepath.Join(dir, "a.bin"), []byte("mine"), 0600); err != nil {
		t.Fatal(err)
	}
	v := addT(t, m, "a")
	select {
	case <-r.started:
	case <-time.After(5 * time.Second):
		t.Fatal("没有清理")
	}
	var saved struct {
		Tasks    []Task
		Cleanups []Cleanup
	}
	if err := fsutil.ReadJSON(m.tasksPath(), &saved); err != nil || len(saved.Tasks) != 1 || saved.Tasks[0].Status != StatusCompleted || saved.Tasks[0].ID != v.ID || len(saved.Cleanups) != 1 {
		t.Fatalf("清理时还没存好：%v %+v", err, saved)
	}
	if b, _ := os.ReadFile(filepath.Join(dir, "a.bin")); string(b) != "mine" {
		t.Fatal("用户文件被覆盖")
	}
	if b, _ := os.ReadFile(saved.Tasks[0].FilePath); string(b) != "new" {
		t.Fatal("成品丢失")
	}
}

func TestSaverRetries(t *testing.T) {
	m, err := New(Options{DataDir: t.TempDir(), Defaults: defaultsFor(t.TempDir())})
	if err != nil {
		t.Fatal(err)
	}
	m.Start()
	defer m.Close()
	if err := os.Mkdir(m.tasksPath(), 0700); err != nil {
		t.Fatal(err)
	}
	m.mu.Lock()
	m.saveLocked()
	m.mu.Unlock()
	time.Sleep(100 * time.Millisecond)
	if err := os.Remove(m.tasksPath()); err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		if b, err := os.ReadFile(m.tasksPath()); err == nil && json.Valid(b) {
			return
		}
		time.Sleep(20 * time.Millisecond)
	}
	t.Error("恢复可写后仍没保存")
}
