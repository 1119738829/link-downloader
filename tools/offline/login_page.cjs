// 安卓登录网页里问「手指底下到顶了没有」的那一段（LoginPage.kt 的 STUCK_AT_TOP），用几个假的网页结构试，不开浏览器、不联网。
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const kotlin = fs.readFileSync(path.resolve(__dirname, '../../android/app/src/main/java/com/videodl/app/LoginPage.kt'), 'utf8');
const script = kotlin.match(/STUCK_AT_TOP = """([\s\S]*?)"""/)[1];

const box = (over = {}) => ({tagName:'DIV', scrollTop:0, touch:'auto', chain:'auto', getRootNode: () => ({}), ...over});
const dialog = {chain:'none'};      // X 的登录弹窗：拉到头了不往外传

/** 从手指底下的那一层往外排。view 是放大以后看得见的那一块 */
function ask(layers, view = {offsetLeft:0, offsetTop:0, width:400, height:800}, fx = 0.5, fy = 0.25) {
    const nodes = layers.map(box);
    nodes.forEach((n, i) => { n.parentElement = nodes[i + 1] || null; });
    const at = [];
    const got = vm.runInNewContext(`(${script})(${fx}, ${fy})`, {
        visualViewport: view, getComputedStyle: n => ({touchAction:n.touch, overscrollBehaviorY:n.chain}),
        document: {elementFromPoint(x, y) { at.push(x, y); return nodes[0] || null; }},
    });
    return {got, at};
}

const page = [{}, {}, {tagName:'BODY'}, {tagName:'HTML'}];
assert.equal(ask(page).got, false, '普通网页：内核自己会说到顶了');
assert.equal(ask([{}, dialog, ...page]).got, true);
assert.equal(ask([{}, {scrollTop:25}, dialog, ...page]).got, false, '弹窗里面滚下去过，先往回滚');
assert.equal(ask([{scrollTop:25, chain:'none'}, ...page]).got, false);
assert.equal(ask([{tagName:'IFRAME'}, dialog, ...page]).got, false, '人机验证在框架里，看不见');
assert.equal(ask([{touch:'none'}, dialog, ...page]).got, false, '滑块要自己接手');
assert.equal(ask([{touch:'pan-x'}, dialog, ...page]).got, false);
for (const touch of ['manipulation', 'pan-y', 'pan-x pan-y']) assert.equal(ask([{touch}, dialog, ...page]).got, true, touch);
assert.equal(ask([]).got, false);
assert.deepEqual(ask(page, {offsetLeft:100, offsetTop:40, width:200, height:400}).at, [200, 140], '放大以后按看得见的那一块算');

// 手指底下在组件（shadow DOM）里面：要钻进去看，再从组件往外看
const inner = box(), host = box({parentElement: box({chain:'none', parentElement:null}), shadowRoot: {elementFromPoint: () => inner}});
inner.parentElement = null;
inner.getRootNode = () => ({host});
const inside = top => { inner.scrollTop = top; return vm.runInNewContext(`(${script})(0.5, 0.5)`, {
    visualViewport: {offsetLeft:0, offsetTop:0, width:400, height:800}, document: {elementFromPoint: () => host},
    getComputedStyle: n => ({touchAction:n.touch, overscrollBehaviorY:n.chain})}); };
assert.equal(inside(0), true);
assert.equal(inside(9), false);

// 直接执行与 WebView 相同的脚本。模拟 DocumentStart、页面重写 viewport 和旧内核的提交回调。
const desktop = kotlin.match(/DESKTOP_VIEWPORT = """([\s\S]*?)"""/)[1];
function loginPage({frame = false, protocol = 'https:', head = null} = {}) {
    const window = {};
    window.top = frame ? {} : window;
    const document = {head, documentElement: {}, createElement: tag => ({tag})};
    const watchers = [];
    class MutationObserver {
        constructor(update) { watchers.push(this); this.update = update; this.targets = new Map(); }
        observe(node, opts) { this.targets.set(node, opts); }
        disconnect() { this.targets.clear(); }
    }
    const load = () => vm.runInNewContext(desktop, {window, document, location: {protocol}, MutationObserver});
    load();
    return {document, load, watchers, change() { watchers.forEach(w => w.update()); }};
}
const makeHead = (...tags) => ({
    tags,
    appendChild(tag) { this.tags.push(tag); },
    querySelectorAll(name) {
        assert.equal(name, 'meta[name="viewport" i]');
        return this.tags.filter(tag => tag.name.toLowerCase() === 'viewport');
    },
});
const mobile = 'width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no';
const checkDesktop = tag => {
    assert.match(tag.content, /width=1[0-9]{3}/);
    assert.match(tag.content, /user-scalable=yes/);
    assert.match(tag.content, /maximum-scale=[5-9]/);
    assert.doesNotMatch(tag.content, /initial-scale|minimum-scale|device-width/);
};
const first = loginPage();
assert.equal(first.watchers.length, 1);
assert.ok(first.watchers[0].targets.get(first.document).subtree);
const title = {name: 'description', content: 'other'};
first.document.head = makeHead(title);
first.change();
assert.equal(first.document.head.tags.length, 2);
checkDesktop(first.document.head.tags[1]);
assert.equal(title.content, 'other');
assert.ok(!first.watchers[0].targets.has(first.document), '不持续监听整个网页的动态内容');
assert.ok(first.watchers[0].targets.get(first.document.head).attributeFilter.includes('content'));
const late = {name: 'Viewport', content: mobile};
first.document.head.appendChild(late);
first.change();
checkDesktop(late);
const rule = late.content;
late.content = mobile;
first.change();
assert.equal(late.content, rule);
Object.defineProperty(late, 'content', {get: () => rule, set() { assert.fail('不应反复写入相同值'); }});
first.change();
first.load();
assert.equal(first.watchers.length, 1, '启动和提交不能重复安装观察器');
first.document.head = makeHead({name: 'viewport', content: mobile});
first.change();
checkDesktop(first.document.head.tags[0]);
const popup = loginPage({head: makeHead({name: 'viewport', content: mobile})});
checkDesktop(popup.document.head.tags[0]);
for (const opts of [{frame: true}, {protocol: 'about:'}, {protocol: 'file:'}]) {
    const skipped = loginPage({...opts, head: makeHead({name: 'viewport', content: mobile})});
    assert.equal(skipped.watchers.length, 0);
    assert.equal(skipped.document.head.tags[0].content, mobile);
}
