package main

import (
	"bufio"
	"context"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"pandl/internal/account"
	"pandl/internal/config"
	"pandl/internal/core"
	"pandl/internal/queue"
	"pandl/internal/share"
)

// 退出时正有一个文件在转存。还没交给网页的，界面照实回「没有发出去」；已经交出去的，也要听到它的回话。
// 收尾时不再听的话，下次打开永远停在「转存结果未确认」，要人自己去云盘核对（X-192）。
// 这里扮演界面：引擎说一句，回一句，不打开浏览器，也不连网。
func TestExitWhileStaging(t *testing.T) {
	const file = `{"id":"source","kind":"drive#file","name":"a.bin","size":"3"}`
	for name, saved := range map[string]bool{"还没交给网页": false, "已经交出去了": true} {
		t.Run(name, func(t *testing.T) {
			dir := t.TempDir()
			key, err := account.NewKeyProtector(make([]byte, 32))
			if err != nil {
				t.Fatal(err)
			}
			store, err := account.Open(filepath.Join(dir, "accounts.dat"), key)
			if err != nil {
				t.Fatal(err)
			}
			if err := store.Put(account.Account{Provider: share.Xunlei, UID: "88", Token: strings.Repeat("a", 32)}); err != nil {
				t.Fatal(err)
			}
			inR, inW := io.Pipe()
			outR, outW := io.Pipe()
			defer inW.Close()
			defer outR.Close()
			out := &writer{w: bufio.NewWriter(outW)}
			b := newBridge(out)
			c, err := core.New(core.Options{DataDir: dir, Defaults: config.Defaults(t.TempDir()), Protector: key, Events: b})
			if err != nil {
				t.Fatal(err)
			}
			s := &server{core: c, out: out, inflight: map[int64]context.CancelFunc{}}
			s.base, s.stop = context.WithCancel(context.Background())
			var begun time.Time
			go func() {
				say := func(line string) { inW.Write([]byte(line + "\n")) }
				web := func(id, result string) {
					say(`{"id":7,"method":"xunleiWebReply","params":{"id":"` + id + `","webResult":` + result + `}}`)
				}
				lines := bufio.NewScanner(outR)
				lines.Buffer(nil, 1<<20)
				for lines.Scan() {
					var m struct {
						Event string
						Data  struct{ ID, Op string }
					}
					if json.Unmarshal(lines.Bytes(), &m) != nil || m.Event != "xunleiWeb" {
						continue
					}
					switch m.Data.Op {
					case "link":
						go web(m.Data.ID, `{"status":"OK","digest":"`+strings.Repeat("a", 40)+`","file":`+file+`}`)
					case "stage":
						begun = time.Now()
						go say(`{"id":9,"method":"shutdown"}`)
					case "cancel":
						if saved {
							time.AfterFunc(300*time.Millisecond, func() {
								web(m.Data.ID, `{"status":"OK","dir":"tempdir","backup":"newcopy","owned":true}`)
							})
						} else {
							go web(m.Data.ID, `{"error":"unsent"}`)
						}
					}
				}
			}()
			if _, err := c.Queue.Add(queue.AddRequest{Provider: share.Xunlei, Name: "a.bin", Size: 3, SaveDir: t.TempDir(),
				Source: json.RawMessage(`{"share":"ShareTest","id":"source","name":"a.bin","size":3}`)}); err != nil {
				t.Fatal(err)
			}
			c.Queue.Start()
			s.serve(inR, b)
			if spent := time.Since(begun); spent > 3*time.Second {
				t.Error("退出等得太久", spent)
			}
			raw, err := os.ReadFile(filepath.Join(dir, "tasks.json"))
			if err != nil {
				t.Fatal(err)
			}
			var list struct {
				Tasks []struct {
					Status string
					Source struct {
						Pending bool
						Receipt []byte
					}
				}
			}
			if err := json.Unmarshal(raw, &list); err != nil || len(list.Tasks) != 1 {
				t.Fatal("任务没有存下来", err, string(raw))
			}
			got := list.Tasks[0]
			if got.Source.Pending || got.Status != string(queue.StatusQueued) || (len(got.Source.Receipt) > 0) != saved {
				t.Errorf("下次打开接不上：%s", raw)
			}
		})
	}
}
