package telegram

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"time"

	"github.com/gotd/td/tg"

	"pandl/internal/fsutil"
)

const (
	scanLifetime = 7 * 24 * time.Hour
	maxSavedRows = 5000
	maxScanFile  = 8 << 20
	maxScanBytes = 48 << 20
	maxScanFiles = 128
)

// 消息数相同也可能刚好一增一删。须在线取得相同的频道版本、历史可见范围和分类计数。
type scanVersion struct {
	Login    string
	Owner    int64
	Peer     int64
	PeerKind string
	Pts      int
	MinID    int
	Hidden   bool
}

type scanScope struct {
	version    scanVersion
	login      loginStamp
	generation uint64
	counts     map[string]int
}

type savedScan struct {
	Version scanVersion
	Kind    string
	Total   int
	Saved   int64
	Rows    []savedItem
}

// Item 的公开字段用于显示，其余只保存核对附件所需的编号和图片尺寸。
type savedItem struct {
	Item
	MediaID   int64
	PhotoSize string
}

func cacheChannel(c *tg.Channel) bool {
	return !c.Min && !c.Left && !c.Noforwards && !c.Restricted && !c.BannedRights.ViewMessages
}

func (s *store) scope(t target, full *tg.ChannelFull, counts map[string]int, login loginStamp) *scanScope {
	channel, ok := t.chat.(*tg.Channel)
	if !ok || (t.Kind != kindChannel && t.Kind != kindGroup) || !cacheChannel(channel) || t.ID == 0 ||
		full == nil || full.ID != t.ID || full.Pts <= 0 ||
		full.TTLPeriod != 0 || s.prot == nil || s.path == "" {
		return nil
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.loggingOut || s.st.User == nil || s.st.User.ID != login.user || s.generation != login.generation {
		return nil
	}
	// 老版本的登录没有缓存标识。第一次使用时补上，失败就只执行在线读取。
	if s.st.ScanID == "" {
		s.st.ScanID = rand.Text()
		if err := s.saveLocked(); err != nil {
			s.st.ScanID = ""
			return nil
		}
	}
	return &scanScope{version: scanVersion{
		Login: s.st.ScanID, Owner: login.user, Peer: t.ID, PeerKind: t.Kind, Pts: full.Pts,
		MinID: full.AvailableMinID, Hidden: full.HiddenPrehistory,
	}, login: login, generation: s.cacheGeneration, counts: maps.Clone(counts)}
}

func (s *store) acceptsLocked(c *scanScope) bool {
	return !s.loggingOut && s.st.User != nil && s.st.User.ID == c.login.user && s.generation == c.login.generation &&
		s.cacheGeneration == c.generation && s.st.ScanID == c.version.Login
}

// 只记录从最新消息开始的连续前缀。后页有遗漏、顺序异常或版本变动时，仍能从最后一条有效记录继续。
func (c *scanScope) track(pos *scanPos, kind string, r tg.MessagesMessagesClass, items []*Item) {
	page, ok := r.(*tg.MessagesChannelMessages)
	if !ok || page.Inexact || page.Pts != c.version.Pts || page.Count != c.counts[kind] || pos.msgs != len(pos.ids) ||
		len(items) != len(page.Messages) || pos.msgs >= maxSavedRows {
		return
	}
	for _, raw := range page.Chats {
		if chat, ok := raw.(*tg.Channel); ok && chat.ID == c.version.Peer && !cacheChannel(chat) {
			return
		}
	}
	for i, it := range items {
		msg, ok := page.Messages[i].(*tg.Message)
		if !ok || msg.Noforwards || msg.TTLPeriod != 0 || len(msg.RestrictionReason) != 0 ||
			it.MsgID <= c.version.MinID || len(pos.ids) >= maxSavedRows || len(pos.ids) >= page.Count ||
			len(pos.ids) > 0 && it.MsgID >= pos.ids[len(pos.ids)-1] {
			break
		}
		pos.ids = append(pos.ids, it.MsgID)
	}
}

var scanFile = regexp.MustCompile(`^[0-9a-f]{64}\.tgs(?:\.tmp-[0-9]+)?$`)

func (s *store) scanDir() (string, error) {
	dir := filepath.Join(filepath.Dir(s.path), "telegram-scans")
	info, err := os.Lstat(dir)
	if os.IsNotExist(err) {
		return dir, nil
	}
	if err != nil || !info.IsDir() || info.Mode()&os.ModeSymlink != 0 {
		return "", errors.New("Telegram 缓存目录不可用")
	}
	return dir, nil
}

func (c *scanScope) fileName(kind string) string {
	v := c.version
	key := fmt.Sprintf("%s:%d:%s:%d:%s", v.Login, v.Owner, v.PeerKind, v.Peer, kind)
	return fmt.Sprintf("%x.tgs", sha256.Sum256([]byte(key)))
}

func (s *store) saveScan(sess *chanSession, pos *scanPos, kind string) {
	c := sess.cache
	entry := savedScan{Version: c.version, Kind: kind, Total: c.counts[kind], Saved: time.Now().Unix()}
	sess.mu.Lock()
	for _, id := range pos.ids {
		it := sess.items[id]
		if it == nil || it.Protected || it.ttl != 0 {
			break
		}
		src := it.source(sess.peer, sess.login.user)
		if src.DocID == 0 {
			break
		}
		entry.Rows = append(entry.Rows, savedItem{Item: *it, MediaID: src.DocID, PhotoSize: src.Photo})
	}
	sess.mu.Unlock()
	for i := range entry.Rows {
		row := &entry.Rows[i]
		for _, text := range []*string{&row.Caption, &row.Title, &row.Song, &row.Performer, &row.Mime} {
			*text = linkRe.ReplaceAllString(urlRe.ReplaceAllString(*text, ""), "")
		}
	}
	for len(entry.Rows) > 0 {
		data, err := json.Marshal(entry)
		if err != nil {
			return
		}
		if len(data) > maxScanFile-4096 {
			entry.Rows = entry.Rows[:len(entry.Rows)/2]
			continue
		}
		sealed, err := s.prot.Protect(data)
		if err != nil || len(sealed) > maxScanFile {
			return
		}
		s.mu.Lock()
		defer s.mu.Unlock()
		dir, err := s.scanDir()
		if err == nil && s.acceptsLocked(c) && fsutil.WriteFileAtomic(filepath.Join(dir, c.fileName(kind)), sealed) == nil {
			_ = trimScans(dir, false)
		}
		return
	}
}

func (s *store) readScan(c *scanScope, kind string) *savedScan {
	if c.counts[kind] <= 0 {
		return nil
	}
	dir, err := s.scanDir()
	if err != nil {
		return nil
	}
	path := filepath.Join(dir, c.fileName(kind))
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() || info.Size() <= 0 || info.Size() > maxScanFile {
		return nil
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	data, err = s.prot.Unprotect(data)
	var entry savedScan
	if err != nil || json.Unmarshal(data, &entry) != nil || entry.Version != c.version ||
		entry.Kind != kind || entry.Total != c.counts[kind] {
		return nil
	}
	age := time.Since(time.Unix(entry.Saved, 0))
	n := len(entry.Rows)
	if age < 0 || age > scanLifetime || n == 0 || n > maxSavedRows || n > entry.Total {
		return nil
	}
	for i, row := range entry.Rows {
		if row.MsgID <= c.version.MinID || row.ID != strconv.Itoa(row.MsgID) || row.MediaID == 0 || row.Protected ||
			row.Name == "" || fsutil.SanitizeName(row.Name) != row.Name || i > 0 && row.MsgID >= entry.Rows[i-1].MsgID ||
			kindFilters[row.Kind] == nil || (row.Kind == KindPhoto) != (row.PhotoSize != "") {
			return nil
		}
	}
	return &entry
}

// 打开频道与切换分类之间，成员、历史可见范围和消息都可能变化。仅命中候选时在线复核，
// 不持有存储或会话锁。内容变化从最新一条开始读，访问收紧则通知界面撤下整张卡片。
func (m *Manager) restoreScan(ctx context.Context, api *tg.Client, sess *chanSession, pos *scanPos, res *ScanResult) error {
	s, c := m.store, sess.cache
	entry := s.readScan(c, res.Kind)
	if entry == nil {
		return nil
	}
	if !m.sessionActive(sess) {
		return sess.expired()
	}
	peer := sess.peer
	peer.FromCache = true
	r, err := api.ChannelsGetFullChannel(ctx, &tg.InputChannel{ChannelID: peer.ID, AccessHash: peer.Hash})
	if err != nil {
		return err
	}
	if err := m.checkChats(ctx, api, peer, r.Chats); err != nil {
		return err
	}
	full, ok := r.FullChat.(*tg.ChannelFull)
	v := c.version
	if !ok || full.ID != v.Peer || full.TTLPeriod != 0 || full.AvailableMinID > v.MinID || full.HiddenPrehistory && !v.Hidden {
		return errInaccessible
	}
	if full.Pts != v.Pts || full.AvailableMinID != v.MinID || full.HiddenPrehistory != v.Hidden {
		return nil
	}
	filter := kindFilters[res.Kind]
	counts, err := api.MessagesGetSearchCounters(ctx, &tg.MessagesGetSearchCountersRequest{
		Peer: inputPeer(peer), Filters: []tg.MessagesFilterClass{filter},
	})
	if err != nil {
		return err
	}
	if !slices.ContainsFunc(counts, func(counter tg.MessagesSearchCounter) bool {
		return counter.Filter.TypeID() == filter.TypeID() && !counter.Inexact && counter.Count == entry.Total
	}) {
		return nil
	}
	sess.mu.Lock()
	defer sess.mu.Unlock()
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.acceptsLocked(c) || sess.revoked.Load() {
		return nil
	}
	for _, row := range entry.Rows {
		if old := sess.items[row.MsgID]; old != nil && !old.source(sess.peer, sess.login.user).sameAttachment(row.sourceID()) {
			return nil
		}
	}
	for i := range entry.Rows {
		row := &entry.Rows[i]
		it := sess.items[row.MsgID]
		if it == nil {
			it = &row.Item
			it.cachedID, it.photoSize = row.MediaID, row.PhotoSize
			sess.items[it.MsgID] = it
			if it.Grouped != "" && it.Caption != "" {
				sess.albums[it.Grouped] = it.Caption
			}
		}
		res.Items = append(res.Items, it)
		pos.ids = append(pos.ids, it.MsgID)
	}
	n := len(entry.Rows)
	pos.loaded, pos.msgs, pos.total = n, n, entry.Total
	pos.offset, pos.done = pos.ids[n-1], n == entry.Total
	res.Loaded, res.Scanned, res.Total, res.Done, res.Cached = n, n, entry.Total, pos.done, true
	return nil
}

func (row savedItem) sourceID() taskSource {
	return taskSource{MsgID: row.MsgID, DocID: row.MediaID, Photo: row.PhotoSize, Size: row.Size}
}

// ClearScanCache 只移除本软件写的频道扫描记录，已打开的卡片、下载和登录都不动。
func (m *Manager) ClearScanCache() error {
	m.store.mu.Lock()
	defer m.store.mu.Unlock()
	return m.store.clearScansLocked()
}

func (s *store) clearScansLocked() error {
	s.cacheGeneration++ // 清除动作前已打开的会话不能把旧数据重新写回
	if s.path == "" {
		return nil
	}
	dir, err := s.scanDir()
	if err != nil {
		return err
	}
	return trimScans(dir, true)
}

func trimScans(dir string, all bool) error {
	entries, err := os.ReadDir(dir)
	if os.IsNotExist(err) {
		return nil
	}
	failed := err != nil
	var files []os.FileInfo
	for _, entry := range entries {
		if !scanFile.MatchString(entry.Name()) {
			continue
		}
		info, err := entry.Info()
		if err != nil {
			failed = true
		} else if info.Mode().IsRegular() {
			files = append(files, info)
		}
	}
	slices.SortFunc(files, func(a, b os.FileInfo) int { return b.ModTime().Compare(a.ModTime()) })
	var size int64
	for i, info := range files {
		size += info.Size()
		if all || time.Since(info.ModTime()) > scanLifetime || i >= maxScanFiles || size > maxScanBytes {
			if err := os.Remove(filepath.Join(dir, info.Name())); err != nil && !os.IsNotExist(err) {
				failed = true
			}
		}
	}
	if failed {
		return errors.New("部分 Telegram 频道缓存无法清除，请稍后重试")
	}
	return nil
}
