"""两端、几种语言之间约好的东西对不对得上。不联网、不编译、不用手机，几秒钟跑完。

- 版本号：电脑版、手机版、发布说明是不是同一版；两端锁的解析内核一样不一样、和装着的一样不一样；
- 手机版 Kotlin 按名字叫 Python（callAttr）、Python 按名字叫 Kotlin 的回调：名字在不在、参数个数对不对。
  写错了编译不会报，运行到那一步才出错，有的还被当成「进度显示失败」悄悄跳过；
- 两端发给网盘引擎的请求、认得的事件，和 pan/cmd/pan-engine/main.go 对不对得上；
- 手机版带的 app/*.py 够不够（build.gradle.kts 的同步名单），函数里面的 import 也查。

运行：.venv\\Scripts\\python.exe tools\\test_consistency.py [类名]
"""
import ast
import glob
import importlib.metadata
import os
import re
import subprocess
import sys
import unittest

from testkit import BRIDGE, ROOT

sys.path.insert(0, ROOT)
APP = os.path.join(ROOT, 'app')
KOTLIN = os.path.join(ROOT, 'android', 'app', 'src', 'main', 'java', 'com', 'videodl', 'app')
GRADLE = os.path.join(ROOT, 'android', 'app', 'build.gradle.kts')
ENGINE = os.path.join(ROOT, 'pan', 'cmd', 'pan-engine', 'main.go')


def read(*path):
    with open(os.path.join(*path), encoding='utf-8') as f:
        return f.read()


def sources(folder, ext):
    return {os.path.basename(p): read(p) for p in sorted(glob.glob(os.path.join(folder, '*' + ext)))}


def report(test, bad):
    """有对不上的就不过，一行一个全列出来"""
    if bad:
        test.fail('对不上：\n  ' + '\n  '.join(bad))


def one(pattern, text, what):
    """正好找到一处，返回括号里的；一处都没有、或者有好几处，说明写法变了，这里的测试要跟着改"""
    got = re.findall(pattern, text, re.M)
    if len(got) != 1:
        raise AssertionError(f'{what}：应该正好有一处，找到 {len(got)} 处')
    return got[0]


# ---------------------------------------------------------------- 粗略地读 Kotlin（不是真的编译，够查名字和参数个数）

PAIRS = {'(': ')', '[': ']', '{': '}'}


class Kt:
    """text = 去掉注释的源码；code = 再去掉字符串里的内容，数括号、逗号用。去掉的地方填空格，两份的位置和原文对得上"""

    def __init__(self, src):
        src += '\n'
        text, code = list(src), list(src)

        def hide(a, b, *outs):
            for k in range(a, b):
                for out in outs:
                    out[k] = '\n' if src[k] == '\n' else ' '

        def char(i):
            return src.index("'", i + (3 if src[i + 1] == '\\' else 2)) + 1

        def string(i):
            """i 是开头的引号，返回结尾引号的后一个位置。字符串模板 ${…} 里的代码也算字符串的内容"""
            q = '"""' if src.startswith('"""', i) else '"'
            i += len(q)
            while not src.startswith(q, i):
                if q == '"' and src[i] == '\\':
                    i += 2
                elif src.startswith('${', i):
                    i = template(i + 2)
                else:
                    i += 1
            return i + len(q)

        def template(i):
            depth = 1
            while depth:
                if src[i] == '"':
                    i = string(i)
                    continue
                if src[i] == "'":
                    i = char(i)
                    continue
                depth += {'{': 1, '}': -1}.get(src[i], 0)
                i += 1
            return i

        i = 0
        while i < len(src):
            j = i + 1
            if src.startswith('//', i):
                j = src.index('\n', i)
                hide(i, j, text, code)
            elif src.startswith('/*', i):
                j = src.index('*/', i) + 2
                hide(i, j, text, code)
            elif src[i] in '"\'':
                j = (string if src[i] == '"' else char)(i)
                hide(i + 1, j - 1, code)
            i = j
        self.text, self.code = ''.join(text), ''.join(code)

    def close(self, i):
        """code[i] 是左括号：配对的右括号在哪"""
        want = []
        for k in range(i, len(self.code)):
            c = self.code[k]
            if c in PAIRS:
                want.append(PAIRS[c])
            elif c == want[-1]:
                want.pop()
                if not want:
                    return k
        raise AssertionError('括号没有配上')

    def split(self, i):
        """code[i] 是左括号：里面按最外层的逗号分开，返回每一段的原文"""
        end = self.close(i)
        inner = self.code[i + 1:end]
        while True:                                     # 类型里的逗号不算：Map<String, Int>
            plain = re.sub(r'<[\w\s,.?*]*>', lambda m: ' ' * len(m.group()), inner)
            if plain == inner:
                break
            inner = plain
        out, start, depth = [], 0, 0
        for k, c in enumerate(inner + ','):
            depth += (c in PAIRS) - (c in PAIRS.values())
            if c == ',' and not depth:
                out.append(self.text[i + 1 + start:i + 1 + k].strip())
                start = k + 1
        return [x for x in out if x]

    def calls(self, pattern):
        """每一处 pattern(…)：(匹配到的, 参数的原文)"""
        for m in re.finditer(pattern + r'\(', self.code):
            yield m, self.split(m.end() - 1)

    def line(self, m):
        return self.code.count('\n', 0, m.start()) + 1

    def methods(self, name):
        """类 / object / interface 里的方法：{名字: 能接受的参数个数}"""
        m = re.search(rf'\b(?:class|object|interface)\s+{name}\b', self.code)
        if not m:
            return None
        i = m.end()
        if self.code[i:].lstrip().startswith('('):      # 跳过构造函数的参数
            i = self.close(self.code.index('(', i))
        i = self.code.index('{', i)
        end, out, depth, k = self.close(i), {}, 0, i + 1
        for f in re.finditer(r'((?:@\w+\s+)*)((?:\w+\s+)*)fun\s+(\w+)\s*\(', self.code[:end]):
            if f.start() < i:
                continue
            depth += sum((c == '{') - (c == '}') for c in self.code[k:f.start()])
            k = f.start()
            if depth or 'private' in f.group(2):
                continue
            args = self.split(f.end() - 1)
            least = len(args) - sum('=' in a for a in args) if '@JvmOverloads' in f.group(1) else len(args)
            out[f.group(3)] = range(least, len(args) + 1)
        return out


def text_of(arg):
    """参数是写死的字符串：返回里面的字；「if (…) "a" else "b"」返回两个；不是就返回空的"""
    return re.findall(r'"(\w+)"', arg)


# ---------------------------------------------------------------- 手机版：Kotlin ↔ Python

def functions(src):
    """Python 文件最外层的函数：{名字: 能接受的参数个数}"""
    out = {}
    for f in ast.parse(src).body:
        if isinstance(f, ast.FunctionDef):
            n = len(f.args.posonlyargs + f.args.args)
            out[f.name] = range(n - len(f.args.defaults), 1000 if f.args.vararg else n + 1)
    return out


def bridge_problems(kotlin, bridges):
    """Kotlin 里每个 callAttr("名字", …)：桥（android_bridge.py、cloud_bridge.py）里有没有、参数个数对不对。返回 (查了几处, 问题)"""
    bad, n = [], 0
    for file, src in kotlin.items():
        kt = Kt(src)
        where = dict(re.findall(r'val (\w+) by lazy \{ Python\.getInstance\(\)\.getModule\("(\w+)"\)', kt.text))
        for m, args in kt.calls(r'(\w+)\.callAttr'):
            n += 1
            at = f'{file}:{kt.line(m)}'
            funcs, name = bridges.get(where.get(m.group(1))), text_of(args[0])
            if funcs is None:
                bad.append(f'{at} 看不出 {m.group(1)} 是哪个 Python 文件')
            elif len(name) != 1:
                bad.append(f'{at} 函数名要直接写出来：{args[0]}')
            elif name[0] not in funcs:
                bad.append(f'{at} {where[m.group(1)]}.py 里没有 {name[0]}')
            elif len(args) - 1 not in funcs[name[0]]:
                bad.append(f'{at} {name[0]} 给了 {len(args) - 1} 个参数，要 {funcs[name[0]].start}～{funcs[name[0]].stop - 1} 个')
    return n, bad


# Python 拿着 Kotlin 的对象按名字叫：(文件, 在哪个函数 / 类里，空 = 整个文件, 叫它什么, Kotlin 的类)
CALLBACKS = [
    ('android_bridge', 'init', 'crypto', 'SecureStore'),
    ('android_bridge', '', '_media_caps', 'MediaCaps'),
    ('android_bridge', '', '_js_engine', 'JsEngine'),
    ('android_bridge', 'set_page_fetcher', 'f', 'PageFetcher'),
    ('android_bridge', 'parse', 'note', 'ParseNote'),
    ('android_bridge', '_SafeCallback', 'self._cb', 'DownloadCallback'),
    ('android_bridge', 'app_download', 'callback', 'DownloadCallback'),
    ('android_bridge', 'core_update', 'callback', 'ProgressCallback'),
    ('android_bridge', 'comments_fetch', 'callback', 'CommentCallback'),
    ('cloud_bridge', '', '_trash', 'CloudTrash'),
    ('cloud_bridge', 'login', 'opener', 'CloudOpener'),
]


def callback_problems(kotlin, bridges):
    """Python 叫的 Kotlin 方法：类里有没有、参数个数对不对。bridges = {文件名: 源码}"""
    bad = []
    code = {f: Kt(s) for f, s in kotlin.items()}
    for mod, scope, who, cls in CALLBACKS:
        tree = ast.parse(bridges[mod])
        if scope:
            tree = next((x for x in tree.body if getattr(x, 'name', '') == scope), None)
        methods = next((m for m in (kt.methods(cls) for kt in code.values()) if m is not None), None)
        at = f'{mod}.{scope or "…"} 的 {who}'
        if tree is None or methods is None:
            bad.append(f'{at}：没有 {scope if tree is None else cls} 了，CALLBACKS 这张表要跟着改')
            continue
        uses = [x for x in ast.walk(tree) if isinstance(x, ast.Attribute) and ast.unparse(x.value) == who]
        count = {id(x.func): 1000 if any(isinstance(a, ast.Starred) for a in x.args) else len(x.args)
                 for x in ast.walk(tree) if isinstance(x, ast.Call)}
        if not uses:
            bad.append(f'{at}：没有用到了，CALLBACKS 这张表要跟着改')
        for x in uses:
            n = count.get(id(x))
            if x.attr not in methods:
                bad.append(f'{at}.{x.attr}：Kotlin 的 {cls} 里没有')
            elif n is not None and n < 1000 and n not in methods[x.attr]:
                bad.append(f'{at}.{x.attr}：给了 {n} 个参数，Kotlin 那边要 {methods[x.attr].stop - 1} 个')
    return bad


class BridgeTest(unittest.TestCase):
    """手机版 Kotlin 和 Python 之间互相叫的名字"""

    @classmethod
    def setUpClass(cls):
        cls.kotlin = sources(KOTLIN, '.kt')
        cls.python = {f[:-3]: s for f, s in sources(BRIDGE, '.py').items()}

    def funcs(self, **changed):
        return {f: functions(changed.get(f, s)) for f, s in self.python.items()}

    def test_every_call_into_python(self):
        n, bad = bridge_problems(self.kotlin, self.funcs())
        report(self, bad)
        self.assertGreater(n, 60, '只找到这么几处：Kotlin 里叫 Python 的写法变了，上面的查法要跟着改')

    def test_every_call_back_into_kotlin(self):
        report(self, callback_problems(self.kotlin, self.python))

    def test_catches_a_deleted_bridge_function(self):
        """真的查得出来：桥里少一个函数、多一个必填的参数、Kotlin 少给一个参数"""
        src = self.python['android_bridge']
        gone = src.replace('def danmaku_prepare(', 'def danmaku_prepare_old(')
        self.assertIn('没有 danmaku_prepare', ''.join(bridge_problems(self.kotlin, self.funcs(android_bridge=gone))[1]))
        more = src.replace('def needs_queue(url):', 'def needs_queue(url, why):')
        self.assertIn('needs_queue 给了 1 个参数', ''.join(bridge_problems(self.kotlin, self.funcs(android_bridge=more))[1]))
        less = dict(self.kotlin, **{'PyBridge.kt': self.kotlin['PyBridge.kt'].replace('"parse_move", id, sectionId', '"parse_move", id')})
        self.assertIn('parse_move 给了 1 个参数', ''.join(bridge_problems(less, self.funcs())[1]))

    def test_catches_a_renamed_callback(self):
        """真的查得出来：Kotlin 的回调改了名字（Python 那边会悄悄跳过，点取消停不下来）、有默认值但没写 @JvmOverloads"""
        def swap(file, a, b):
            self.assertIn(a, self.kotlin[file])
            return dict(self.kotlin, **{file: self.kotlin[file].replace(a, b)})
        renamed = swap('PyBridge.kt', 'fun is_cancelled()', 'fun isCancelled()')
        self.assertIn('is_cancelled：Kotlin 的 DownloadCallback 里没有', ''.join(callback_problems(renamed, self.python)))
        strict = swap('PageFetcher.kt', '@JvmOverloads', '')
        self.assertIn('fetch：给了 2 个参数，Kotlin 那边要 3 个', ''.join(callback_problems(strict, self.python)))

    def test_kotlin_reader(self):
        """注释、字符串里的括号和逗号不算数"""
        kt = Kt('''val a = f("x, ${if (b) "1, (" else ")"}", ',', g(1, 2), /* 3, */ h { it, 4 }) // )
                   val b = f("""
                     a "b", ( """, Map<String, Int>())''')
        self.assertEqual([4, 2], [len(args) for _m, args in kt.calls(r'\bf')])
        kt = Kt('class A(val x: (Int, Int) -> Unit) { fun a(p: Map<String, Int>, q: Int = 1) {}\n'
                'private fun b() {}\n object In { fun c() {} }\n @JvmOverloads @Synchronized fun d(x: Int, y: Int = 2) = 1 }')
        self.assertEqual({'a': range(2, 3), 'd': range(1, 3)}, kt.methods('A'))


# ---------------------------------------------------------------- 网盘引擎：两端 ↔ main.go

def engine_side(go):
    """main.go 认得的请求、发出去的事件、参数名"""
    def body(start):
        i = go.index(start)
        return go[i:go.index('\n}', i)]
    cases = body('func (s *server) dispatch(') + body('func (s *server) telegram(')
    methods = {x for line in re.findall(r'^\tcase (".+?):', cases, re.M) for x in re.findall(r'"(\w+)"', line)}
    methods |= set(re.findall(r'req\.Method == "(\w+)"', go))
    return methods, set(re.findall(r'event\{Event: "(\w+)"', go)), set(re.findall(r'json:"(\w+)', body('type params struct')))


def python_requests(files):
    """电脑版发给引擎的请求：(在哪, 方法名, {参数名})；看不出方法名的，方法名是空的。
    浏览器的调试接口（cdp.call('Page.navigate')）长得一样，不算"""
    def names(x):
        if isinstance(x, ast.IfExp):
            return names(x.body) + names(x.orelse)
        return [x.value] if isinstance(x, ast.Constant) and isinstance(x.value, str) else []

    def keys(x):
        return {k.value for k in x.keys if isinstance(k, ast.Constant)} if isinstance(x, ast.Dict) else set()
    for file, src in files.items():
        for x in ast.walk(ast.parse(src)):
            if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr in ('call', 'call_sync') and x.args:
                got = names(x.args[0])
                if ast.unparse(x.func.value).endswith('cdp') or any('.' in g for g in got):
                    continue
                args = x.args[1:2] + [k.value for k in x.keywords if k.arg == 'params']
                for name in got or ['']:
                    yield f'{file}:{x.lineno}', name, keys(args[0]) if args else set()
            elif isinstance(x, ast.Dict) and 'method' in keys(x):       # 自己拼的整条请求（取消）
                part = {k.value: v for k, v in zip(x.keys, x.values) if isinstance(k, ast.Constant)}
                for name in names(part['method']):
                    yield f'{file}:{x.lineno}', name, keys(part.get('params'))


def kotlin_requests(files):
    """手机版发给引擎的请求，格式和上面一样"""
    for file, src in files.items():
        kt = Kt(src)
        who = r'(?<![\w.])(?:PanEngine\.)?' if file == 'PanEngine.kt' else r'\bPanEngine\.'
        for m, args in kt.calls(who + r'(?:call|callBlocking)'):
            at = f'{file}:{kt.line(m)}'
            if kt.code[:m.start()].endswith('fun ') or file == 'PanEngine.kt' and args[0] == 'method':
                continue                                                # 它们自己的定义
            keys = set(re.findall(r'\.put\("(\w+)"', args[1])) if len(args) > 1 else set()
            for name in text_of(args[0]) or ['']:
                yield at, name, keys
        for m in re.finditer(r'\.put\("method", "(\w+)"\)\.put\("params", JSONObject\(\)\.put\("(\w+)"', kt.text):
            yield f'{file}:{kt.line(m)}', m.group(1), {m.group(2)}


class EngineTest(unittest.TestCase):
    """两端发给网盘引擎的请求、收的事件"""

    @classmethod
    def setUpClass(cls):
        cls.methods, cls.events, cls.params = engine_side(read(ENGINE))

    def check(self, requests, least):
        requests, bad = list(requests), []
        for at, name, keys in requests:
            if name not in self.methods:
                bad.append(f'{at} 引擎没有 {name}' if name else f'{at} 看不出发的是什么请求')
            elif keys - self.params:
                bad.append(f'{at} {name} 的参数 {"、".join(sorted(keys - self.params))} 引擎不认')
        report(self, bad)
        self.assertGreater(len(requests), least, '只找到这么几处：发请求的写法变了，上面的查法要跟着改')

    def test_engine_side(self):
        self.assertLessEqual({'openShare', 'tgOpen', 'shutdown', 'cancel', 'removeMany'}, self.methods)
        self.assertLessEqual({'ids', 'sessionId', 'request'}, self.params)
        inline = read(ENGINE).split('var inline = ', 1)[1].split('\n}', 1)[0]
        self.assertEqual(set(), set(re.findall(r'"(\w+)": true', inline)) - self.methods, 'inline 里有不存在的方法')

    def test_desktop_requests(self):
        self.check(python_requests(sources(APP, '.py')), 50)

    def test_desktop_net_methods(self):
        """pan._NET_METHODS：要连网的请求，发之前先告诉引擎代理"""
        names = ast.literal_eval(one(r'^_NET_METHODS = (\{.+\})', read(APP, 'pan.py'), '_NET_METHODS'))
        self.assertEqual(set(), names - self.methods)

    def test_phone_requests(self):
        self.check(kotlin_requests(sources(KOTLIN, '.kt')), 45)

    def test_both_sides_know_every_event(self):
        self.assertIn('tasks', self.events)
        pan = read(APP, 'pan.py')
        self.assertEqual(self.events, {x for x in re.findall(r"if ev == '(\w+)'", pan) if x[0] != '_'}, 'app/pan.py 的 _dispatch')
        kt = Kt(read(KOTLIN, 'PanEngine.kt'))
        i = kt.code.index('{', kt.text.index('when (msg.optString("event"))'))
        self.assertEqual(self.events, set(re.findall(r'^\s*"(\w+)" ->', kt.text[i:kt.close(i)], re.M)), 'PanEngine.kt 的 dispatch')


# ---------------------------------------------------------------- 手机版带上了哪些 app/*.py

# 没带上，但只在电脑上走得到的：哪个函数里 → 用到谁
PC_ONLY = {
    'core.site_cookies_fresh': 'site_login',                    # 前面先判断了是不是 Windows
    'core.site_logged_in': 'site_login',
    'core.DownloadManager._build_opts': 'ffdl',                 # DownloadManager 是电脑版的下载队列，手机用 android_bridge.download
    'core.DownloadManager._embed_subs': 'proc_job',
    'core.DownloadManager._make_gif': 'gif',
    'sniffer._browser_for': 'site_login',                       # 手机用系统的网页组件，不开浏览器
}


def app_imports(src):
    """这份 Python 用到的同目录模块（app/ 里的）：(模块, 在哪个函数里，最外层是空的)"""
    def walk(node, inside):
        for x in ast.iter_child_nodes(node):
            names = []
            if isinstance(x, ast.ImportFrom) and (x.level == 1 or (x.module or '').split('.')[0] == 'app'):
                mod = x.module if x.level else (x.module + '.').split('.', 1)[1].strip('.')
                names = [mod.split('.')[0]] if mod else [a.name for a in x.names]
            elif isinstance(x, ast.Import):
                names = [a.name.split('.')[1] for a in x.names if a.name.startswith('app.')]
            yield from ((n, inside) for n in names)
            named = isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            yield from walk(x, f'{inside}.{x.name}'.strip('.') if named else inside)
    return list(walk(ast.parse(src), ''))


class AndroidSyncListTest(unittest.TestCase):
    """手机版只带上 build.gradle.kts 的 syncPythonCore 里列出的 app/*.py：用到的同目录模块都要在里面。
    开头的 import 漏了，手机版一启动就 ImportError；函数里的漏了，用到那个功能才出错"""

    @classmethod
    def setUpClass(cls):
        gradle = read(GRADLE)
        block = gradle[gradle.index('register<Sync>("syncPythonCore")'):]
        cls.listed = set(re.findall(r'"(\w+)\.py"', block[:block.index('into(layout')]))
        cls.modules = {f[:-3] for f in os.listdir(APP) if f.endswith('.py')}

    def test_listed_files_exist(self):
        self.assertIn('core', self.listed)
        self.assertEqual(set(), self.listed - self.modules, '名单里有，app/ 里没有')

    def test_every_import_is_listed(self):
        used = set()
        for name in sorted(self.listed):
            for mod, inside in app_imports(read(APP, name + '.py')):
                if mod not in self.modules or mod in self.listed:
                    continue
                at = f'{name}.{inside}'.strip('.')
                used.add(at)
                self.assertEqual(PC_ONLY.get(at), mod, f'app/{name}.py 的 {inside or "开头"} 用到 app/{mod}.py，但 build.gradle.kts 的同步名单里没有。'
                                                       '手机走得到就加进名单，走不到就写进 PC_ONLY')
        self.assertEqual(set(), set(PC_ONLY) - used, '这几个不用再写在 PC_ONLY 里了')

    def test_bridges_use_listed_modules(self):
        for file, src in sources(BRIDGE, '.py').items():
            for mod, inside in app_imports(src):
                if mod in self.modules:
                    self.assertIn(mod, self.listed, f'{file} 的 {inside} 用到 app/{mod}.py，但同步名单里没有')


# ---------------------------------------------------------------- 版本号

def numbers(v):
    return tuple(int(x) for x in v.split('.'))


class VersionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = one(r"^APP_VERSION = '([\d.]+)'", read(APP, '__init__.py'), 'APP_VERSION')
        cls.gradle, cls.needs = read(GRADLE), read(ROOT, 'requirements.txt')

    def test_both_apps(self):
        self.assertEqual(self.version, one(r'^\s*versionName = "([\d.]+)"', self.gradle, 'versionName'), '电脑版和手机版的版本号不一样')

    def test_version_code_grows(self):
        """每一版的 versionCode 都要比上一版大，不然手机不认是新版本。和最近一次发布的（git 标签）比；没有标签就跳过"""
        def git(*a):
            r = subprocess.run(['git', '-C', ROOT, *a], capture_output=True)
            return r.stdout.decode('utf-8') if r.returncode == 0 else ''
        old = [t[1:] for t in git('tag', '--list', 'v*').split() if re.fullmatch(r'v\d+(\.\d+)+', t) and numbers(t[1:]) < numbers(self.version)]
        if not old:
            self.skipTest('没有以前版本的 git 标签')
        last = max(old, key=numbers)
        code = r'^\s*versionCode = (\d+)'
        before = one(code, git('show', f'v{last}:android/app/build.gradle.kts'), f'{last} 的 versionCode')
        self.assertGreater(int(one(code, self.gradle, 'versionCode')), int(before), f'versionCode 要比 {last} 的大')

    def test_parser_core(self):
        """解析内核（yt-dlp 和配套的 yt-dlp-ejs）：两端锁的是同一个版本，装着的也是它"""
        for pip, kotlin in (('yt-dlp', 'ytDlpVersion'), ('yt-dlp-ejs', 'ytDlpEjsVersion')):
            want = one(rf'^{pip}(?:\[[^\]]*\])?==([\d.]+)', self.needs, f'requirements.txt 的 {pip}')
            self.assertEqual(want, one(rf'^val {kotlin} = "([\d.]+)"', self.gradle, kotlin), f'{pip}：requirements.txt 和 build.gradle.kts 不一样')
            self.assertEqual(numbers(want), numbers(importlib.metadata.version(pip)), f'{pip}：装着的不是 requirements.txt 里锁的版本')

    def test_release_notes(self):
        """更新窗口照这个结构显示：第一行是署名，第二行是这一端的镜像地址（写裸网址，旧版软件不认 Markdown 链接）"""
        from app import app_update
        path = os.path.join(ROOT, '发布说明', self.version + '.md')
        self.assertTrue(os.path.isfile(path), f'还没写 发布说明/{self.version}.md')
        for platform, tail in (('windows', 'windows-setup.exe'), ('android', 'android.apk')):
            top = app_update.parse_notes(read(path), platform)[0]
            self.assertEqual('', top['title'], '「## 更新内容」下面先写署名和镜像地址，再分「### 新功能」这些组')
            self.assertEqual(2, len(top['items']), top['items'])
            self.assertRegex(top['items'][0], r'^本次更新由.+完成$')
            self.assertTrue(top['items'][1].endswith(f'：{app_update.MIRROR}LinkDownloader-{self.version}-{tail}'), top['items'][1])


if __name__ == '__main__':
    unittest.main()
