package queue

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"pandl/internal/engine"
	"pandl/internal/fsutil"
)

// 单文件种子的实际写入位置在 .pandl 外还有一层 .part。
// 多文件种子在 .pandl 目录下直接按稳定的相对名写入。
func (t *Task) workingPath() string {
	path := t.FilePath + partialExt
	if t.BTPart {
		path += ".part"
	}
	return path
}

func torrentChanged() error {
	return engine.Permanent(errors.New("种子临时文件已变动或无法确认归属，已停止下载，请检查保存目录"))
}

// 仅使用本任务的文件。每一层已有目录都要检查，不能跟着链接在别处创建文件。
func reserveTorrentOutput(root, rel string) (OutputFile, error) {
	if rel != "" {
		if !filepath.IsLocal(rel) || filepath.Clean(rel) != rel {
			return OutputFile{}, torrentChanged()
		}
		parent := filepath.Dir(rel)
		var dirs []string
		for ; parent != "."; parent = filepath.Dir(parent) {
			dirs = append(dirs, parent)
		}
		for i := len(dirs) - 1; i >= 0; i-- {
			p := filepath.Join(root, dirs[i])
			if err := os.Mkdir(p, 0755); err != nil && !os.IsExist(err) {
				return OutputFile{}, engine.WriteError(err)
			}
			if st, e := os.Lstat(p); e != nil || !st.IsDir() || st.Mode()&os.ModeSymlink != 0 {
				return OutputFile{}, torrentChanged()
			}
		}
	}
	h, err := os.OpenFile(filepath.Join(root, rel), os.O_CREATE|os.O_EXCL|os.O_RDWR, 0644)
	if os.IsExist(err) {
		return OutputFile{}, torrentChanged()
	}
	if err != nil {
		return OutputFile{}, engine.WriteError(err)
	}
	defer h.Close()
	st, err := h.Stat()
	if err != nil {
		return OutputFile{}, engine.WriteError(err)
	}
	id := fileID(h, st)
	if id == "" {
		return OutputFile{}, torrentChanged()
	}
	return OutputFile{Relative: rel, ID: id, Size: st.Size(), Modified: st.ModTime().UnixNano()}, nil
}

// 新任务在下载开始前独占所选文件；暂停重开只能重新打开登记过的原件。
// 部分旧任务已登记的是 rel.part；核实文件身份后才允许迁回 rel。
func (m *Manager) prepareTorrent(ctx context.Context, t *Task, selected []string) error {
	root := t.FilePath + partialExt
	single := len(selected) == 0
	if single {
		selected = []string{""}
	} else {
		if err := os.Mkdir(root, 0755); err != nil && !os.IsExist(err) {
			return engine.WriteError(err)
		}
		if st, err := os.Lstat(root); err != nil || !st.IsDir() || st.Mode()&os.ModeSymlink != 0 {
			return torrentChanged()
		}
	}
	prior := make(map[string]OutputFile, len(t.Outputs))
	for _, f := range t.Outputs {
		if _, exists := prior[f.Relative]; exists {
			return torrentChanged()
		}
		prior[f.Relative] = f
	}
	if single && (t.BTPart || len(prior) == 0) {
		if _, err := os.Lstat(root); !os.IsNotExist(err) {
			return torrentChanged()
		}
	}
	// 所有旧记录都必须对应当前选择，避免改名后把另一项的文件当成自己的。
	allowed := make(map[string]bool, len(selected))
	for _, rel := range selected {
		if allowed[rel] || !single && (allowed[rel+".part"] || !filepath.IsLocal(rel) || rel == "." || filepath.Clean(rel) != rel) {
			return torrentChanged()
		}
		allowed[rel] = true
		if !single {
			if prior[rel].ID != "" && prior[rel+".part"].ID != "" {
				return torrentChanged()
			}
			allowed[rel+".part"] = true
		}
	}
	for rel := range prior {
		if !allowed[rel] {
			return torrentChanged()
		}
	}
	if single {
		root += ".part"
	}
	// 中途取消、撞名或磁盘错误时，撤回本轮的空文件和旧件改名。路径已被替换就不碰。
	var created, migrated []OutputFile
	registered := false
	defer func() {
		if registered {
			return
		}
		for _, f := range created {
			f.remove(root, false)
		}
		for _, old := range migrated {
			name := strings.TrimSuffix(old.Relative, ".part")
			if now, ok := identify(root, name, false); ok && now.ID == old.ID && now.Modified == old.Modified && now.Size == old.Size {
				_ = fsutil.RenameNew(filepath.Join(root, name), filepath.Join(t.workingPath(), old.Relative))
			}
		}
	}()
	for _, rel := range selected {
		if err := ctx.Err(); err != nil {
			return err
		}
		f, ok := prior[rel]
		legacy := single && !t.BTPart && ok
		if !single && !ok {
			f, legacy = prior[rel+".part"]
		}
		if legacy {
			if now, ok := identify(t.workingPath(), f.Relative, false); !ok || now != f {
				return torrentChanged()
			}
			src := filepath.Join(t.workingPath(), f.Relative)
			if err := fsutil.RenameNew(src, filepath.Join(root, rel)); err != nil {
				return torrentChanged()
			}
			migrated = append(migrated, f)
			delete(prior, f.Relative)
			f.Relative = rel
		} else if !ok {
			var err error
			f, err = reserveTorrentOutput(root, rel)
			if err != nil {
				return err
			}
			created = append(created, f)
		}
		prior[rel] = f
	}
	outputs := make([]OutputFile, 0, len(selected))
	for _, rel := range selected {
		outputs = append(outputs, prior[rel])
	}
	if len(outputs) != len(prior) {
		return torrentChanged()
	}
	m.mu.Lock()
	t.Tracking = true
	t.Outputs = outputs
	t.BTPart = single
	m.saveLocked()
	m.mu.Unlock()
	registered = true
	if err := m.flush(); err != nil {
		return engine.Permanent(fmt.Errorf("无法保存种子文件记录：%w", err))
	}
	return nil
}

// 只更新本次实际持有的文件，不能用收尾时碰巧在同一路径的替换件刷新所有权。
func (m *Manager) recordTorrent(t *Task, complete bool, guard *engine.OutputGuard) error {
	root := t.workingPath()
	if complete {
		root = t.FilePath + partialExt
	}
	outputs := make([]OutputFile, 0, len(t.Outputs))
	var size int64
	changed := false
	for _, prev := range t.Outputs {
		now, ok := identify(root, prev.Relative, false)
		if !ok || now.ID != prev.ID || !guard.Unchanged(prev.Relative, now.Size, now.Modified) {
			changed = true
			outputs = append(outputs, prev)
			continue
		}
		outputs = append(outputs, now)
		size += now.Size
	}
	m.mu.Lock()
	t.Outputs = outputs
	if complete {
		t.BTPart = false
	}
	m.mu.Unlock()
	if changed || complete && (len(outputs) == 0 || size != t.Size) {
		return torrentChanged()
	}
	return nil
}

// 整个目录改名会把用户后来放入的文件一起移走。交付前遇到额外条目就保留现场。
func checkTorrentTree(root string, outputs []OutputFile) error {
	if len(outputs) == 1 && outputs[0].Relative == "" {
		return nil
	}
	known := map[string]bool{".": true}
	for _, f := range outputs {
		known[f.Relative] = true
		for p := filepath.Dir(f.Relative); !known[p]; p = filepath.Dir(p) {
			known[p] = true
		}
	}
	return filepath.WalkDir(root, func(p string, d os.DirEntry, err error) error {
		if err != nil {
			return engine.WriteError(err)
		}
		rel, err := filepath.Rel(root, p)
		if err != nil || !known[rel] || d.Type()&os.ModeSymlink != 0 {
			return engine.Permanent(errors.New("种子临时目录里有其他文件，请先移出这些文件再重试"))
		}
		return nil
	})
}
