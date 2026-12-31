package telegram

import (
	"context"
	"fmt"
	"path/filepath"
	"strings"
	"testing"

	"github.com/gotd/td/bin"
	"github.com/gotd/td/tg"
)

// plain 是不加密的假保护器（测试用）。
type plain struct{}

func (plain) Protect(b []byte) ([]byte, error)   { return b, nil }
func (plain) Unprotect(b []byte) ([]byte, error) { return b, nil }

// fakeTG 是假的 Telegram 服务器：按请求的类型回一个准备好的结果，并记下收到过哪些请求。
type fakeTG struct {
	answer func(in bin.Encoder) (bin.Encoder, error)
	calls  []string
}

func (f *fakeTG) Invoke(_ context.Context, in bin.Encoder, out bin.Decoder) error {
	f.calls = append(f.calls, strings.TrimSuffix(strings.TrimPrefix(fmt.Sprintf("%T", in), "*tg."), "Request"))
	r, err := f.answer(in)
	if err != nil {
		return err
	}
	var b bin.Buffer
	if err := r.Encode(&b); err != nil {
		return err
	}
	return out.Decode(&b)
}

func (f *fakeTG) count(name string) (n int) {
	for _, c := range f.calls {
		if c == name {
			n++
		}
	}
	return n
}

func testManager(t *testing.T) *Manager {
	t.Helper()
	st, err := openStore(filepath.Join(t.TempDir(), "telegram.dat"), plain{})
	if err != nil {
		t.Fatal(err)
	}
	if err := st.setUser(&User{ID: 1, Name: "我"}); err != nil {
		t.Fatal(err)
	}
	return &Manager{store: st, sessions: map[string]*chanSession{}}
}

var (
	fakeSelf   = &tg.User{ID: 1, AccessHash: 11, Self: true, FirstName: "我"}
	fakeFriend = &tg.User{ID: 2, AccessHash: 22, FirstName: "小明", Username: "xiaoming"}
	fakeBot    = &tg.User{ID: 777, AccessHash: 33, Bot: true, BotInfoVersion: 1, FirstName: "文件机器人", Username: "file_bot"}
	// 频道的 ID 和机器人的一样（两套编号，会撞上）
	fakeChannel = &tg.Channel{ID: 777, AccessHash: 44, Title: "某频道", Broadcast: true, Photo: &tg.ChatPhotoEmpty{}}
)

func fakeDialogs() *tg.MessagesDialogs {
	d := &tg.MessagesDialogs{
		Chats: []tg.ChatClass{fakeChannel},
		Users: []tg.UserClass{fakeSelf, fakeFriend, fakeBot},
	}
	for i, p := range []tg.PeerClass{&tg.PeerUser{UserID: 2}, &tg.PeerUser{UserID: 777}, &tg.PeerChannel{ChannelID: 777}, &tg.PeerUser{UserID: 1}} {
		d.Dialogs = append(d.Dialogs, &tg.Dialog{Peer: p, TopMessage: 10 + i})
		d.Messages = append(d.Messages, &tg.Message{ID: 10 + i, PeerID: p, Date: 1000 + i})
	}
	return d
}

func TestDialogsListBotsAndSaved(t *testing.T) {
	m := testManager(t)
	srv := &fakeTG{answer: func(in bin.Encoder) (bin.Encoder, error) { return fakeDialogs(), nil }}
	ds, err := m.dialogs(context.Background(), tg.NewClient(srv))
	if err != nil {
		t.Fatal(err)
	}
	var got []string
	for _, d := range ds {
		got = append(got, fmt.Sprintf("%s|%s|%s|%d", d.Kind, d.Title, d.URL, d.Date))
	}
	want := []string{
		"saved|收藏夹|tg://saved|1003", // 收藏夹在最前面
		"bot|文件机器人|https://t.me/file_bot|1001",
		"channel|某频道|https://t.me/c/777|1002",
	}
	if strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Fatalf("对话列表：\n%s\n应该是：\n%s", strings.Join(got, "\n"), strings.Join(want, "\n"))
	}
	// 机器人和频道的 ID 一样，缓存不能互相盖掉
	if p, _ := m.store.peer(peerIDKey(777)); p.Kind != kindChannel || p.Hash != 44 {
		t.Fatalf("缓存的频道 = %+v", p)
	}
	if p, _ := m.store.peer(peerNameKey("file_bot")); p.Kind != kindBot || p.Hash != 33 {
		t.Fatalf("缓存的机器人 = %+v", p)
	}
}

func TestDialogsRefreshPinnedAndPrivate(t *testing.T) {
	m := testManager(t)
	ds := fakeDialogs()
	ds.Dialogs[2].(*tg.Dialog).Pinned = true
	srv := &fakeTG{answer: func(in bin.Encoder) (bin.Encoder, error) {
		req := in.(*tg.MessagesGetDialogsRequest)
		if req.OffsetID != 0 || req.ExcludePinned || req.Hash != 0 {
			t.Fatal("打开或刷新时应从置顶对话开始重新读取")
		}
		return ds, nil
	}}
	api := tg.NewClient(srv)
	read := func(private bool) []Dialog {
		t.Helper()
		rows, err := m.dialogsFor(t.Context(), api, private)
		if err != nil {
			t.Fatal(err)
		}
		return rows
	}
	first := read(false)
	if len(first) != 3 || first[1].Title != fakeChannel.Title {
		t.Fatalf("收藏夹后应先列出置顶的对话，实际 %v", first)
	}
	before := read(true)
	if len(before) != 1 || before[0].Token == "" {
		t.Fatal("应只显示已有私聊")
	}
	ds.Dialogs[2].(*tg.Dialog).Pinned = false
	left := *fakeChannel
	left.Left = true
	joined := &tg.Channel{ID: 333, AccessHash: 111, Title: "刚加入", Broadcast: true, Photo: &tg.ChatPhotoEmpty{}}
	ds.Chats = []tg.ChatClass{&left, joined}
	ds.Users = append(ds.Users, &tg.User{ID: 5, AccessHash: 55, FirstName: "新私聊"})
	ds.Dialogs = append(ds.Dialogs, &tg.Dialog{Peer: &tg.PeerChannel{ChannelID: 333}, Pinned: true},
		&tg.Dialog{Peer: &tg.PeerUser{UserID: 5}, Pinned: true})
	after := read(false)
	if len(after) != 3 || after[1].ID != 333 || after[2].Kind != kindBot {
		t.Fatalf("重新读取时应移除已退出频道，显示新加入和新置顶的频道，实际 %v", after)
	}
	now := read(true)
	if len(now) != 2 || now[0].Title != "新私聊" || now[1].Token != before[0].Token || now[0].Token == now[1].Token {
		t.Fatalf("私聊应更新顺序并保留未过期的选择，实际 %v", now)
	}
}

func TestDialogsShortPageAndPinCursor(t *testing.T) {
	m := testManager(t)
	page := 0
	srv := &fakeTG{answer: func(in bin.Encoder) (bin.Encoder, error) {
		page++
		req := in.(*tg.MessagesGetDialogsRequest)
		d := fakeDialogs()
		switch page {
		case 1:
			// 第一页不足 100 个，置顶频道的最后发言比普通对话更早，不能拿它当翻页位置。
			d.Dialogs[2].(*tg.Dialog).Pinned = true
			return &tg.MessagesDialogsSlice{Count: 4, Dialogs: d.Dialogs[1:3], Users: d.Users, Chats: d.Chats, Messages: d.Messages}, nil
		case 2:
			peer, ok := req.OffsetPeer.(*tg.InputPeerUser)
			if !ok || !req.ExcludePinned || peer.UserID != fakeBot.ID || req.OffsetID != 11 || req.OffsetDate != 1001 {
				t.Fatalf("下一页应跳过置顶且按最近的普通对话继续，得到 %+v", req)
			}
			return d, nil // 跨页重复
		}
		t.Fatal("应在完整页停止")
		return nil, nil
	}}
	got, err := m.dialogsFor(t.Context(), tg.NewClient(srv), true)
	if err != nil || len(got) != 1 || got[0].Title != fakeFriend.FirstName || page != 2 {
		t.Fatalf("首屏没有私聊时也要继续翻页，得到 %#v，%v", got, err)
	}
}

func TestDialogsDiscardPreviousAccount(t *testing.T) {
	m := testManager(t)
	srv := &fakeTG{answer: func(in bin.Encoder) (bin.Encoder, error) {
		if err := m.store.setUser(&User{ID: 10}); err != nil {
			t.Fatal(err)
		}
		return fakeDialogs(), nil
	}}
	rows, err := m.dialogs(t.Context(), tg.NewClient(srv))
	if err == nil || len(rows) != 0 || len(m.store.st.Peers) > 0 {
		t.Fatal("换号后的旧响应不能返回或进入新账号的频道索引")
	}
}

func TestDialogsMultiplePagesKeepPinOrder(t *testing.T) {
	m := testManager(t)
	page := 0
	srv := &fakeTG{answer: func(in bin.Encoder) (bin.Encoder, error) {
		page++
		req := in.(*tg.MessagesGetDialogsRequest)
		first, last, count := 1, 100, 121
		if page == 2 {
			peer, ok := req.OffsetPeer.(*tg.InputPeerChannel)
			if !ok || !req.ExcludePinned || peer.ChannelID != 100 || req.OffsetDate != 900 || req.OffsetID != 11 {
				t.Fatalf("下一页位置错误：%+v", req)
			}
			first, last, count = 100, 121, 119 // 边界重复一条，第二页不含两条置顶
		} else if page > 2 {
			t.Fatal("已读完整个列表，不能重复翻页")
		}
		part := &tg.MessagesDialogsSlice{Count: count}
		for i := first; i <= last; i++ {
			id := int64(i)
			peer := &tg.PeerChannel{ChannelID: id}
			part.Chats = append(part.Chats, &tg.Channel{ID: id, AccessHash: id + 200, Broadcast: true, Title: fmt.Sprintf("频道 %d", i), Photo: &tg.ChatPhotoEmpty{}})
			part.Dialogs = append(part.Dialogs, &tg.Dialog{Peer: peer, Pinned: i == 4 || i == 9, TopMessage: 11})
			part.Messages = append(part.Messages, &tg.Message{PeerID: peer, ID: 11, Date: 1000 - i})
		}
		return part, nil
	}}
	rows, err := m.dialogs(t.Context(), tg.NewClient(srv))
	if err != nil || len(rows) != 122 || !rows[1].Pinned || rows[1].ID != 4 || rows[2].ID != 9 ||
		rows[3].ID != 1 || rows[100].ID != 100 || rows[121].ID != 121 || page != 2 {
		t.Fatalf("多页对话应保持置顶顺序并去重，得到 %d 条，%v", len(rows), err)
	}
}

func TestResolveReassignedUsername(t *testing.T) {
	m := testManager(t)
	m.store.putPeers(m.store.currentLogin(), Peer{Kind: kindChannel, ID: 15, Hash: 44, Username: "channel_name"})
	srv := &fakeTG{answer: func(in bin.Encoder) (bin.Encoder, error) {
		old := &tg.Channel{ID: 15, AccessHash: 44, Username: "renamed", Photo: &tg.ChatPhotoEmpty{}}
		current := &tg.Channel{ID: 18, AccessHash: 55, Username: "channel_name", Photo: &tg.ChatPhotoEmpty{}}
		switch in.(type) {
		case *tg.ChannelsGetChannelsRequest:
			return &tg.MessagesChats{Chats: []tg.ChatClass{old}}, nil
		case *tg.ContactsResolveUsernameRequest:
			return &tg.ContactsResolvedPeer{Peer: &tg.PeerChannel{ChannelID: 18}, Chats: []tg.ChatClass{current}}, nil
		}
		return nil, fmt.Errorf("意外请求 %T", in)
	}}
	res, err := m.resolveUsername(t.Context(), tg.NewClient(srv), "channel_name")
	if err != nil || res.ID != 18 {
		t.Fatal("原用户名已被新频道使用，不应继续打开旧频道")
	}
}

func TestResolveBotAndUser(t *testing.T) {
	m := testManager(t)
	srv := &fakeTG{answer: func(in bin.Encoder) (bin.Encoder, error) {
		switch r := in.(type) {
		case *tg.ContactsResolveUsernameRequest:
			u := fakeBot
			if r.Username == "xiaoming" {
				u = fakeFriend
			}
			return &tg.ContactsResolvedPeer{Peer: &tg.PeerUser{UserID: u.ID}, Users: []tg.UserClass{u}}, nil
		case *tg.UsersGetUsersRequest:
			return &tg.UserClassVector{Elems: []tg.UserClass{fakeBot}}, nil
		}
		return nil, fmt.Errorf("没想到的请求 %T", in)
	}}
	api := tg.NewClient(srv)
	for i := 0; i < 2; i++ {
		r, err := m.resolve(context.Background(), api, Link{Username: "file_bot"})
		if err != nil || r.Kind != kindBot || r.user == nil || r.url() != "https://t.me/file_bot" {
			t.Fatalf("第 %d 次：%+v, %v", i+1, r, err)
		}
	}
	// 第二次用缓存的 ID 查，不再查用户名（Telegram 对查用户名限制得很严）
	if n := srv.count("ContactsResolveUsername"); n != 1 {
		t.Fatalf("查了 %d 次用户名：%v", n, srv.calls)
	}
	if _, err := m.resolve(context.Background(), api, Link{Username: "xiaoming"}); err == nil || !strings.Contains(err.Error(), "收藏夹") {
		t.Fatalf("朋友的用户名应该提示转发到收藏夹，得到 %v", err)
	}
	r, err := m.resolve(context.Background(), api, Link{Saved: true})
	if err != nil || r.Kind != kindSaved || r.ID != 1 || r.url() != SavedURL {
		t.Fatalf("收藏夹：%+v, %v", r, err)
	}
	if _, ok := inputPeer(r.Peer).(*tg.InputPeerSelf); !ok {
		t.Fatal("收藏夹应该用 InputPeerSelf")
	}
}

// 普通群、私聊和收藏夹共用消息号。即使只查一条，也要指定对话和范围。
func TestPrivateMessagesRequest(t *testing.T) {
	m := testManager(t)
	var selected Peer
	srv := &fakeTG{answer: func(in bin.Encoder) (bin.Encoder, error) {
		switch r := in.(type) {
		case *tg.UsersGetFullUserRequest:
			user := fakeFriend
			if selected.Kind == kindBot {
				user = fakeBot
			}
			return &tg.UsersUserFull{FullUser: tg.UserFull{ID: user.ID}, Users: []tg.UserClass{user}}, nil
		case *tg.MessagesGetHistoryRequest:
			if fmt.Sprint(r.Peer) != fmt.Sprint(inputPeer(selected)) || r.MaxID != 6 || r.MinID != 4 || r.OffsetID != 6 || r.Limit != 1 {
				return nil, fmt.Errorf("对话或范围不符：%+v", r)
			}
			var id tg.PeerClass = &tg.PeerUser{UserID: selected.ID}
			out := &tg.MessagesMessages{}
			if selected.Kind == kindChat {
				id = &tg.PeerChat{ChatID: selected.ID}
				out.Chats = []tg.ChatClass{&tg.Chat{ID: selected.ID, Photo: &tg.ChatPhotoEmpty{}}}
			}
			out.Messages = []tg.MessageClass{&tg.Message{ID: 5, PeerID: id}, &tg.Message{ID: 5, PeerID: &tg.PeerUser{UserID: 99}}}
			return out, nil
		}
		return nil, fmt.Errorf("不应调用 %T", in)
	}}
	for _, p := range []Peer{{Kind: kindDirect, ID: 2, Hash: 22}, {Kind: kindBot, ID: 777, Hash: 33}, {Kind: kindSaved, ID: 1}, {Kind: kindChat, ID: 42}} {
		selected = p
		if msgs, err := m.getMessages(context.Background(), tg.NewClient(srv), p, []int{5}); err != nil || len(msgs) != 1 || !p.owns(msgs[0]) {
			t.Fatalf("%s：%v, %v", p.Kind, msgs, err)
		}
	}
	if srv.count("MessagesGetMessages") != 0 || srv.count("MessagesGetHistory") != 4 || len(srv.calls) != 6 {
		t.Fatalf("请求：%v", srv.calls)
	}
}

func TestOpenNote(t *testing.T) {
	bot, saved, ch := Peer{Kind: kindBot}, Peer{Kind: kindSaved}, Peer{Kind: kindChannel}
	some := map[string]int{KindFile: 1}
	for _, c := range []struct {
		p      Peer
		l      Link
		counts map[string]int
		want   string
	}{
		{bot, Link{Start: "abc"}, some, "取件链接"},
		{bot, Link{}, nil, "还没有给你发过文件"},
		{bot, Link{}, some, ""},
		{saved, Link{Saved: true}, nil, "转发到收藏夹"},
		{saved, Link{Saved: true}, some, ""},
		{ch, Link{}, nil, ""},
	} {
		got := openNote(c.p, c.l, c.counts)
		if (c.want == "") != (got == "") || !strings.Contains(got, c.want) {
			t.Errorf("%s %+v %v → %q，应该有 %q", c.p.Kind, c.l, c.counts, got, c.want)
		}
	}
}
