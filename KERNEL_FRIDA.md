# 内核版 Frida 使用指南（OnePlus Ace 6T / PLR110，Android 16）

本仓库是官方 [Frida](https://github.com/frida/frida) **17.32.3** 的 fork，并在此基础上加入了让
Barebone 内核代理（kernel agent）能在 OnePlus Ace 6T（型号 `PLR110`，代号 `canoe`，Android 16，
内核 `6.12.38-android16-5-g954191637931-ab14525421-lotus-4k`）上稳定工作的补丁、预编译内核模块和此指南。

> 这不是官方 Frida 发布版，也不是 rusda 一类的隐藏/反检测魔改。它保留官方 Frida 的协议与客户端兼容性，
> 只针对内核模块的两处设备兼容问题做了修改。请只在自己的设备上用于授权测试/研究。

本仓库的 submodule `subprojects/frida-core` 指向配套 fork：
[`sqkam/frida-core`](https://github.com/sqkam/frida-core)，分支 `kernel-frida-plr110`，包含实际源码改动。

---

## 1. 和原版 Frida 有什么区别？

Barebone 的内核目标（Linux kernel module、XNU kext 等）从 Frida 17.18 起属于官方能力；官方仓库提供源码，
但**不会**为每一台 Android 设备预编译可加载的 `frida-agent.ko`。本 fork 在官方 17.32.3 上增加了：

### 1.1 修复 `Process.enumerateThreads()` 导致内核挂死

原版 `frida-core/src/barebone/agent/src/linux/processes.rs` 的 `running_task_ids()` 会在
持有 `tasklist_lock`（此时本地 IRQ/抢占关闭）期间调用 `Vec::collect()`。在 PLR110 上线程数有 1000+
时，`Vec` 多次扩容分配会触发内核异常/挂起。本 fork 把 `Vec::with_capacity(MAX_TASKS)` 移到加锁之前，
持锁期间只遍历和写入，不再分配：

```rust
let mut ids = Vec::with_capacity(MAX_TASKS);

let flags = lock_tasklist();
ids.extend(tasks_of(layout.init, layout.list).map(|task| read_id(task, layout)));
unlock_tasklist(flags);
```

修复后，真机上 `Process.enumerateThreads()` 返回约 1000–1100 个线程，`Process.enumerateModules()`
返回约 673 个模块（包含 `vmlinux`、`frida_agent.ko` 及 vendor 模块）。

### 1.2 暂时禁用 `open_control_channel()`（重要差异）

原版在 worker 启动时会调用 `kernel::open_control_channel()`，安装：
- `prctl` 控制通道 Hook（用于 Barebone 的免 ptrace 用户态进程注入）
- `cloak` 的 `/proc` 读取 Hook（隐藏线程/内存范围/fd，并让内核侧的 `/proc` 视图一致）

在 PLR110 的 6.12.38 内核上，干净重建的启用版本在 `insmod` 后立即让系统挂起/重启；A/B 测试进一步确认：
**只保留 `prctl` Hook、完全跳过 cloak 时仍会崩**。由于 KernelPatch/APatch 并未启用，这不是它们造成的冲突，
更可能是该 Hook 回调/目标函数与这台 OEM 内核或当前 Frida 内核代理实现不兼容。
在问题定位并修复前，本 fork 默认注释掉：

```rust
// Disabled on this target: installing Gum's kernel hooks here crashes the system.
// kernel::open_control_channel();
```

因此本 fork 的内核目标**不支持**以下原版 Barebone 功能：
- 通过 `prctl` 魔法从内核向用户态进程注入 agent（Barebone 用户态进程注入）
- `/proc` cloaking（线程、内存范围、fd 对 `/proc` 读取者的隐藏）

其余内核目标功能仍工作：GumJS 脚本执行、`Process.enumerateThreads()`、`Process.enumerateModules()`、
`Interceptor.attach` 按地址插桩内核函数、`NativeFunction`/`Memory` 等不依赖 control channel 的内核 API。
完整兼容性以「官方 Frida 内核目标在无 control channel 时的能力」为准；需要用户态注入/隐藏时请用官方 Frida
（并自行承担内核版本兼容性风险）。

### 1.3 预编译模块与部署资产

官方 Release 提供通用平台包，但不会给你这台 PLR110 内核的 `.ko`。本 fork 额外附带：
- `kernel-frida/dist/frida-agent-17.32.3-plr110-6.12.38-4k.ko`：可直接 `insmod` 的内核模块
- `kernel-frida/dist/linux-kmod.json`、`start-frida.sh`：Barebone device 配置与启动脚本
- `kernel-frida/tools/hook-kernel-demo.py`：真机验证过的内核函数 Hook 示例
- `kernel-frida/patches/frida-core-plr110-fixes.patch`：相对官方 frida-core 的完整补丁文件

内核模块不是通用模块：它按 `6.12.38-android16-5-g954191637931-ab14525421-lotus-4k` + 设备 config +
构建号 `14525421` 的 `Module.symvers` 编译，**不应加载到其他设备/内核**。

### 1.4 没有改变的部分

- Frida 协议、官方客户端、`frida-server` 仍为官方 17.32.3；请用同一版本的 `frida` Python/CLI 客户端连接。
- 内核模块名为 `frida_agent`（`vermagic: 6.12.38-4k SMP preempt mod_unload modversions aarch64`）。
- 没有改名、字符串混淆或反检测处理；也不包含 `frida-server` 二进制（请从官方 Release 下载）。
- `Process.id == 0` 是内核目标本身，不是 user-mode 进程；`Process.enumerateProcesses` 不是 `Process` 上的 API。

---

## 2. 前提条件

- 设备：OnePlus Ace 6T / `PLR110`，arm64，Android 16，当前测试内核
  `6.12.38-android16-5-g954191637931-ab14525421-lotus-4k`（见下文「注意假 `uname`」）。
- Root：KernelSU（`su` 上下文 `u:r:ksu:s0`）即可。实测 KernelPatch/APatch 未启用也不影响本模块加载；
  无需 KernelPatch。
- 宿主：带 `adb` 的 macOS/Linux；Python 3.9+；`pip install frida==17.32.3`（示例脚本依赖）。
- 官方 `frida-server` 17.32.3 Android arm64：
  <https://github.com/frida/frida/releases/download/17.32.3/frida-server-17.32.3-android-arm64.xz>
  解压后的 SHA-256 应为 `9cc616a2683b051b59974f387046b0610d912d8ae6b0dd96a86fdc6b36d21255`。
- 手机解锁并打开无线调试（或使用 USB ADB）。

> 注意假 `uname`：本机 `uname -r` 显示
> `6.12.38-android16-9-g690101101069`（伪造值），真实内核看
> `cat /proc/sys/kernel/osrelease` 或 `/proc/version`：
> `6.12.38-android16-5-g954191637931-ab14525421-lotus-4k`。

目录结构（本仓库）：

```text
kernel-frida/
├── dist/
│   ├── frida-agent-17.32.3-plr110-6.12.38-4k.ko
│   ├── linux-kmod.json
│   └── start-frida.sh
├── patches/frida-core-plr110-fixes.patch
├── tools/hook-kernel-demo.py
└── SHA256SUMS
KERNEL_FRIDA.md
```

---

## 3. 部署（一次）

### 3.1 取得文件

可以直接 clone 本 fork 的 `kernel-frida-plr110` 分支（部署已预编译模块不需要拉全部 submodule）：

```bash
git clone --branch kernel-frida-plr110 --filter=blob:none --no-checkout \
  https://github.com/sqkam/frida.git frida-plr110
cd frida-plr110
git sparse-checkout init --cone
git sparse-checkout set kernel-frida KERNEL_FRIDA.md
git checkout kernel-frida-plr110
```

或者直接在 GitHub 网页下载 `kernel-frida/dist/` 下的文件。文件哈希在本仓库
`kernel-frida/SHA256SUMS` 中；**加载前请校验**。

再下载官方 server 和客户端（宿主）：

```bash
curl -LO https://github.com/frida/frida/releases/download/17.32.3/frida-server-17.32.3-android-arm64.xz
xz -dk frida-server-17.32.3-android-arm64.xz
pip install frida==17.32.3 frida-tools
```

（`frida-tools` 的版本请与 17.32.3 客户端兼容；如果你已有旧环境，新建虚拟环境安装更干净。）

### 3.2 连接设备并推送

```bash
adb connect <手机IP>:<端口>
adb devices -l
# 确认设备在线，记下序列号（例如 192.168.1.50:5555）；下文用 $SERIAL 表示
SERIAL=<手机IP>:<端口>
```

把 `frida-agent-17.32.3-plr110-6.12.38-4k.ko`、`linux-kmod.json`、`start-frida.sh` 和官方
`frida-server-17.32.3-android-arm64` 放到设备的 `/data/local/tmp/`。如果 `adb push` 正常：

```bash
cd frida-plr110/kernel-frida/dist
adb -s "$SERIAL" push frida-agent-17.32.3-plr110-6.12.38-4k.ko /data/local/tmp/frida-agent.ko
adb -s "$SERIAL" push linux-kmod.json /data/local/tmp/linux-kmod.json
adb -s "$SERIAL" push start-frida.sh /data/local/tmp/start-frida.sh
adb -s "$SERIAL" push frida-server-17.32.3-android-arm64 /data/local/tmp/frida-server
```

某些 KernelSU/ROM 环境下 shell 用户 `adb push` 到 `/data/local/tmp` 会被拒绝（`remote couldn't create file: Permission denied`），
或文件写入未落盘。这时用 stdin 流式写入 root 可写路径，并 `sync`：

```bash
adb -s "$SERIAL" shell 'su -c "cat > /data/local/tmp/frida-agent.ko; sync"' \
  < frida-agent-17.32.3-plr110-6.12.38-4k.ko
# linux-kmod.json / start-frida.sh 同理：
adb -s "$SERIAL" shell 'su -c "cat > /data/local/tmp/linux-kmod.json; sync"' < linux-kmod.json
adb -s "$SERIAL" shell 'su -c "cat > /data/local/tmp/start-frida.sh; sync"' < start-frida.sh
adb -s "$SERIAL" shell 'su -c "chmod 644 /data/local/tmp/linux-kmod.json; chmod 755 /data/local/tmp/start-frida.sh"'
```

把 `frida-server` 也放到 `/data/local/tmp/frida-server` 并 `chmod 755`（如果 push 失败可用相同的 stdin 方法，
不过它约 82MB，尽量直接 push 到 `/sdcard` 后 `su cp` 到 `/data/local/tmp` 并 `chmod 755`）。

校验模块，必须与本地 `kernel-frida/SHA256SUMS` 一致：

```bash
adb -s "$SERIAL" shell 'su -c "sha256sum /data/local/tmp/frida-agent.ko"'
# 预期：28a9d080b082d1612bec6ed016c53d021c741f12911f8eff22b68deb6db413bf
```

> 如果重启/断电后 `.ko` 报 `Exec format error`，先重新 `sha256sum`。常见原因是文件未 `sync`
> 或写入被中断导致内容损坏，重新流式写入 + `sync` 即可；**不要**对哈希不一致的模块执行 `insmod`。

### 3.3 加载内核模块

```bash
adb -s "$SERIAL" shell 'su -c "insmod /data/local/tmp/frida-agent.ko; echo rc=$?"'
adb -s "$SERIAL" shell 'su -c "ls -l /dev/frida; grep -i frida /proc/modules"'
```

成功的标志：
- `insmod` 返回 0（注意某些 toybox 的 `insmod` 即使失败也返回 0，要看 `/dev/frida` 和 `/proc/modules`）
- 出现 `crw------- ... /dev/frida`（主次设备号 `10,84`）
- `/proc/modules` 出现 `frida_agent ... Live`，`lsmod` 中引用计数为 0（启动 server 后为 1）

### 3.4 启动 Barebone server

设备端 `start-frida.sh` 内容：

```sh
#!/system/bin/sh
cd /data/local/tmp
export FRIDA_BAREBONE_CONFIG=/data/local/tmp/linux-kmod.json
exec /data/local/tmp/frida-server --device barebone -l 127.0.0.1:27042 >> /data/local/tmp/frida-server.log 2>&1
```

`linux-kmod.json`：

```json
{
  "agent": {
    "type": "resident",
    "transport": {
      "type": "device",
      "path": "/dev/frida"
    }
  }
}
```

在设备上用 `setsid` 后台启动，避免宿主 ADB 断开时被挂断：

```bash
adb -s "$SERIAL" shell 'su -c "cd /data/local/tmp; : > frida-server.log; setsid ./start-frida.sh </dev/null >/dev/null 2>&1 & echo launched"'
adb -s "$SERIAL" shell 'su -c "ps -A | grep -i frida; tail -20 /data/local/tmp/frida-server.log"'
```

`start-frida.sh` 假定 server、json、脚本都在 `/data/local/tmp`；如放到别处，请对应修改脚本里的绝对路径。
`frida-server` 监听设备回环 `127.0.0.1:27042`，不暴露到局域网。

### 3.5 宿主连接并验证

```bash
adb -s "$SERIAL" forward tcp:27042 tcp:27042
frida -H 127.0.0.1:27042 -p 0 -q -e 'console.log("JS in kernel", Process.id, Process.arch)'
```

预期输出包含 `JS in kernel 0 arm64`。`-p 0` 表示内核目标（`Process.id == 0`）。
如果看到 `Unable to start idund ...`：这是 Frida 用户态辅助进程 `idund` 的警告，在只有内核 agent、
未构建/安装 idun 时会出现，**不影响内核目标**的脚本执行。

### 3.6 卸载

```bash
adb -s "$SERIAL" shell 'su -c "killall frida-server 2>/dev/null; rmmod frida_agent"'
```

只应在模块正常工作、worker 可响应停止时 `rmmod`；若设备已因故障失控，直接强制重启。

---

## 4. 怎么用

### 4.1 基础 JS 示例

```bash
# 线程数（修复后可用；PLR110 上约 1000+）
frida -H 127.0.0.1:27042 -p 0 -q -e 'console.log("threads=" + Process.enumerateThreads().length)'
# 模块数（约 673）
frida -H 127.0.0.1:27042 -p 0 -q -e 'console.log("modules=" + Process.enumerateModules().length)'
# 一次跑多个
frida -H 127.0.0.1:27042 -p 0 -q -e 'console.log("id=" + Process.id + " arch=" + Process.arch + " threads=" + Process.enumerateThreads().length + " modules=" + Process.enumerateModules().length)'
```

`Process.enumerateThreads()` 会返回内核里全部任务（包括内核线程）；`Process.enumerateModules()` 返回
`vmlinux`、本次加载的 `frida_agent.ko` 以及 vendor 内核模块。具体数量随系统运行状态变化。

### 4.2 Hook 内核函数（按地址）

内核目标中，最稳妥的方式是从 `/proc/kallsyms` 取真实函数地址后使用 `Interceptor.attach`。
地址受 KASLR + 每次启动变化，**不要写死地址**；`kptr_restrict=2` 时地址为 0，需要在 root 下临时改 0，用完恢复。

自带脚本 `kernel-frida/tools/hook-kernel-demo.py` 已做这些事（临时解析符号地址、恢复原 `kptr_restrict`、
建立 `adb forward`、attach、触发 `--trigger` 命令并打印命中消息）：

```bash
pip install frida==17.32.3
python3 kernel-frida/tools/hook-kernel-demo.py \
  --device "$SERIAL" \
  --symbol __arm64_sys_newfstatat \
  --trigger 'ls /'
```

输出类似（实测）：

```text
hook __arm64_sys_newfstatat @ 0xffffffd6ff04c908 (kptr_restrict restored to 2)
MSG: {'type': 'send', 'payload': {'kind': 'installed', 'address': '0xffffffd6ff04c908'}}
script loaded; triggering: ls /
MSG: {'type': 'send', 'payload': {'kind': 'hit', 'symbol': '__arm64_sys_newfstatat', 'n': 1}}
...
received 6 JS message(s)
```

也可以手动解析地址后写自己的 Python 脚本（会话需要保持活着以接收回调）：

```bash
adb -s "$SERIAL" shell 'su -c "cat /proc/sys/kernel/kptr_restrict"'
adb -s "$SERIAL" shell 'su -c "echo 0 > /proc/sys/kernel/kptr_restrict"'
adb -s "$SERIAL" shell 'su -c "grep -w __arm64_sys_newfstatat /proc/kallsyms | head -1"'
adb -s "$SERIAL" shell 'su -c "echo 2 > /proc/sys/kernel/kptr_restrict"'
```

```python
import frida
dev = frida.get_device_manager().add_remote_device("127.0.0.1:27042")
session = dev.attach(0)                    # 0 = 内核目标
script = session.create_script("""
var t = ptr('0x<上面读到的地址>');
Interceptor.attach(t, {
  onEnter: function (args) { send({hit: true}); }
});
""")
script.on("message", lambda m, d: print(m))
script.load()
# 另开终端触发：adb -s "$SERIAL" shell 'ls /'
```

> 需要看到内核函数地址时临时把 `kptr_restrict` 设为 0，**测试后恢复原值（通常 2）**。
> 本指南与示例脚本只在自有权限/授权测试环境使用。

### 4.3 当前不支持/需要特别注意的 API

- **不要指望用户态进程注入或 `/proc` cloaking**：本 fork 禁用了 `open_control_channel()`，相关能力不可用。
  这是为了在这台设备上保证内核目标不会立刻挂死。
- `Process.enumerateProcesses` 不是 Frida `Process` 对象的 API；不要调用。
- 脚本引擎是内核里的 GumJS/QuickJS 运行时；部分依赖用户态 libc、文件系统、进程注入的 Frida API 在 kernel 目标中不可用或行为不同。
  用 `Process.enumerateThreads/Modules`、`Interceptor.attach`（按地址）、`Memory`/`NativeFunction` 等内核目标支持的
  Barebone API 子集；不确定时先在简单脚本里 try/catch 测试。
- 使用旧版/未修复模块（例如之前没有 `Vec::with_capacity(MAX_TASKS)` 的构建）时，`Process.enumerateThreads()`
  在 PLR110 上会挂死设备。请确认加载的模块 SHA-256 为
  `28a9d080b082d1612bec6ed016c53d021c741f12911f8eff22b68deb6db413bf`。
- 不要把带 control channel 的实验模块 `frida-agent-17.32.3-control-clean.ko`（调试目录中的已知崩机版本）
  放到生产/常用路径；本仓库 `kernel-frida/` 只包含禁用了 control channel 的稳定版。

---

## 5. 仓库与分支

- 本 fork：<https://github.com/sqkam/frida>，分支 `kernel-frida-plr110`（基于官方 tag `17.32.3`）
- 内核源码配套 fork：<https://github.com/sqkam/frida-core>，分支 `kernel-frida-plr110`
  （基于 `frida-core` 17.32.3 对应提交 `034648a90833f90cb12b5e6309b5e16be959a510`，提交包含两处源码修复）
- 本 fork 的 `subprojects/frida-core` gitlink 指向上述 fork 的修复提交；不要用 upstream 的 frida-core
  去 `git submodule update --remote` 覆盖它。
- 源文件补丁（以便 cherry-pick/审计）：`kernel-frida/patches/frida-core-plr110-fixes.patch`

本 fork 的两个改动文件：
1. `subprojects/frida-core/src/barebone/agent/src/linux/processes.rs`：
   `running_task_ids()` 在 `lock_tasklist()` 前预分配 `Vec::with_capacity(MAX_TASKS)`。
2. `subprojects/frida-core/src/barebone/agent/src/lib.rs`：
   注释掉 `kernel::open_control_channel();`（PLR110 上 `prctl` Hook 会导致内核挂起，见 §1.2）。

---

## 6. 从源码构建内核模块（可选）

部署预编译 `.ko` 不需要本节。需要重新构建（或移植到别的内核）时参考以下步骤；原始详细记录在开发记录中。

### 6.1 环境

- Linux 主机/容器（arm64 或 x86_64 均可，但需要 Linux 内核 kbuild 环境）；clang/lld 19 或更新；
  Rust nightly + `rust-src`（本次：rustc `1.103.0-nightly (543beefeb 2026-12-28)`，clang/LLD 19.1.7）。
- Frida 源码：本 fork 的 `kernel-frida-plr110` 分支（至少需要 `subprojects/frida-core` 与 `releng`；
  用 `git clone --recurse-submodules --branch kernel-frida-plr110 https://github.com/sqkam/frida.git` 最简单）。
- Frida SDK：`python3 releng/deps.py sync sdk none-arm64-softfloat_pic <sdk-dir>`
  （需要 `tomlkit` 和 releng 依赖；同步到 `sdk-none-arm64-softfloat_pic`）。
- GumJS devkit（与 Frida 17.32.3 匹配）：
  <https://github.com/frida/frida/releases/download/17.32.3/frida-gumjs-devkit-17.32.3-none-arm64-softfloat_pic.tar.xz>
- 目标内核源码：OnePlus 开源仓库
  `OnePlusOSS/android_kernel_common_oneplus_sm8845`（分支 `oneplus/sm8845_b_16.0.0_ace_6t`，
  本次使用提交 `0f40363da60f5443edc8b083da8fc817432f9e4b`，`Makefile` 为 6.12.38）。
  注意：设备真实内核字符串里的提交 `954191637931` 未能在公开仓库找到；此构建使用该公开首版快照，
  所以是已知设备专属适配，不是逐提交完全一致的内核树。
- `/proc/config.gz`（设备上 `su -c 'cat /proc/config.gz'`）作为内核 `.config`。
- `Module.symvers`：Android CI 中与设备真实内核字符串里 `-ab14525421` 对应的构建号 `14525421`：
  `https://ci.android.com/builds/submitted/14525421/kernel_aarch64/latest/raw/kernel_aarch64_Module.symvers`
  （需用 GET 下载；HEAD 有时返回 404）。
- 厂商 `CONFIG_MODULE_SIG_PROTECT` 会让外部模块 modpost 依赖 `protected_module_names_list`；
  可在内核树根建一个空文件（外部模块不受 GKI 保护名单约束）：
  `printf '\n' > <kernel-src>/protected_module_names_list`。
  同步把上面下载的 `kernel_aarch64_Module.symvers` 放到内核树根为 `Module.symvers`。

### 6.2 准备内核树

```bash
cd <kernel-src>
cp <device-config> .config
cp kernel_aarch64_Module.symvers Module.symvers
printf '\n' > protected_module_names_list
make ARCH=arm64 LLVM=1 olddefconfig modules_prepare
```

（`make olddefconfig` 前确保 `.config` 是设备真实配置，例如 `CONFIG_MODVERSIONS=y`、
`CONFIG_KPROBES=y`、`CONFIG_KALLSYMS_ALL=y`、`CONFIG_SHADOW_CALL_STACK=y`、`CONFIG_ARM64_BTI_KERNEL` 未开启。）

### 6.3 构建模块

```bash
# 在 frida 仓库根（subprojects/frida-core 指向 sqkam/frida-core 的修复分支）
make -C subprojects/frida-core/src/barebone/agent/linux \
  ARCH=arm64 BITS=64 \
  FRIDA_SDK=<sdk-none-arm64-softfloat_pic路径> \
  GUMJS_DEVKIT_DIR=<gumjs-devkit解压目录> \
  KDIR=<kernel-src路径> \
  LLVM=1
```

生成 `subprojects/frida-core/src/barebone/agent/linux/frida-agent.ko` 与 `frida-agent.elf`。
与本仓库预编译产物比较哈希；如只改了 control channel 开关或预分配修复，日志中应看到
`Skipping BTF generation ... due to unavailability of vmlinux` 是正常的（外部模块不需要 vmlinux BTF）。

> 该构建步骤只产出**内核模块**。若需要 `frida-server`/`frida` CLI，请直接使用官方 Release 的 17.32.3 二进制
> （本 fork 未修改 server/客户端）。

---

## 7. 常见问题排查

| 现象 | 原因/处理 |
| --- | --- |
| `uname -r` 与预期不一致 | 本机 `uname` 被改写；用 `/proc/sys/kernel/osrelease` 或 `/proc/version` 看真实内核 |
| `insmod` 提示 `Exec format error` | `.ko` 没写完整/损坏（常见于未 `sync` 就重启）或内核不匹配；重新复制+`sync`+`sha256sum` 对齐本地最终 HASH |
| `insmod` 后没有 `/dev/frida` | 看 `/proc/modules` 是否有 `frida_agent`、看 `dmesg`；若刚加载即死机/重启，可能是误用了 control-channel 或旧模块，换回 `kernel-frida/dist` 最终修复版 |
| `adb push` 到 `/data/local/tmp` 被拒 | KernelSU/ROM 的 shell 写入限制；用 `su -c "cat > ...; sync"` 流式写入，或 push 到 `/sdcard` 后 `su cp` |
| 无线 ADB 偶尔 `offline`/ping 不通 | 先等几秒重连；若恢复后 `uptime` 归零、模块消失，是设备内核崩溃/重启而非普通掉线；需要重启设备并检查是否加载了会崩的版本 |
| `Process.enumerateThreads()` 让设备挂死 | 加载了修复前的模块；使用 SHA-256 `28a9d080...` 的最终模块（含预分配修复） |
| `Unable to start idund ...` | 无害的用户态辅助进程警告；内核目标脚本仍会正常执行 |
| `kallsyms` 地址全是 `0` | `kernel.kptr_restrict` 不是 0；临时 `su -c "echo 0 > /proc/sys/kernel/kptr_restrict"`，读取后恢复原值（通常 2） |
| 想用 `Module.getExportByName`/用户态注入/cloak | 当前 fork 禁用了 control channel；用户态注入/`/proc` cloaking 不可用。内核目标请用地址 Hook；其余 API 以实际 Barebone 支持为准 |

---

## 8. 已知边界与声明

- 仅在一台 OnePlus Ace 6T（PLR110，Android 16，真实内核 `6.12.38-android16-5-g954191637931-ab14525421-lotus-4k`，
  KernelSU，KernelPatch/APatch 未启用）上验证；其他设备/内核不要直接加载此 `.ko`。
- 内核模块加载有让设备内核崩溃/重启的风险；请确保能接受实验风险并在需要时强制重启。使用本仓库即表示你理解风险。
- 本 fork 是实验性适配，不是 Frida 官方项目，也不提供针对反检测/反调试规避的承诺。
- 代码基于官方 Frida 17.32.3 / frida-core 的对应提交；遵循上游许可证。
