# magnet.ai

一个跑在本机的资源雷达。中间一个输入框：说一句你要什么，它去你配的索引器里找，
标出哪些在你这台机器上根本跑不了，按种子好坏排好，点一下交给下载器。下完之后，
它自己进那个文件夹看清楚里面是什么，写好步骤，一步步装，装成功了就把这套手法
记住。

不配任何东西也能用：内置三个直连源，AI 关掉时搜索按原词直搜、安装按本地规则走。

## 跑起来

```bash
git clone https://github.com/Kmrnn9888/magnet.ai && cd magnet.ai
python3 server.py
```

然后打开 <http://127.0.0.1:8125>。只需要 macOS + Python 3.9（系统自带的就够），
没有第三方依赖。

想让它开机就在，把仓库里那个 `radar` 脚本做成 app，或者自己写个 launchd。
第一次运行会在 `~/.radar/` 里生成 `machine.json`（这台机器是什么）和
`config.json`（你的设置）。

首页那面「推荐」墙一开始是空的，因为仓库里不带内容。想要就把 `catalog.py` 跑一遍：
它拿你配的源给清单里每个标题找一条最健康的种子，生成 `catalog.json`，只留在你本地。

## 四样东西，都可以不配

| 要配的 | 不配会怎样 |
|---|---|
| **AI** | 搜索按原词直搜（中文名基本搜不到），安装按 dmg/pkg/zip/exe 的固定套路走。设置页填个 key，或者把 `ai.cmd` 指向本机一个带 terminal 的 CLI（claude / codex / 你自己的），就打开了 |
| **索引器** | 只用内置的三个直连源（TPB / torrents-csv / RarBg）。有 qBittorrent 的话它自带的搜索插件会被自动发现 |
| **下载器** | 自动找 qBittorrent / Transmission / Motrix / Folx / Deluge / Vuze；一个都没有就把磁力复制到剪贴板 |
| **wine 层** | 自动找 CrossOver / Whisky / Homebrew wine。都没有就装不了 Windows 版软件，Mac 原生的一样能装 |

## 三个设计决定

- **模型只提案，不执行。** 它写出来的每一步都要过闸：动作必须在白名单里，路径必须是
  包内此刻真实存在的相对路径，后缀要对得上。编的路径、绝对路径、`..`、后缀不符的
  一律丢弃；丢空了就退回不依赖 AI 的确定性方案。
- **判断不交给模型。** 内核反作弊、Denuvo、Linux 包、只有补丁没有本体——这些是
  `rules.py` 里的硬规则，命中直接标红，模型只在你筛过的结果里挑。
- **不绑定任何一家。** 换下载器、换 wine 层、换 AI 后端，都是改表里一行。

## 它不带什么

不带索引器清单，不带磁力链，不带任何内容。`catalog.json` 和 `essentials.json`
在你本地生成，不进仓库。`innoextract` 用 `brew install innoextract` 装（比塞一个
exe 进仓库干净）；VC6 运行库这类东西放在 `~/.radar/vendor/` 就会被自动补进瓶。

## 已知的边界

- 只在 macOS 上跑过。安装动作是 `hdiutil` / `installer` / `ditto` / `osascript`。
- Highball 还没接上，`providers.py` 里留了位置但命令没验证，所以是关的。
- GUI 向导式安装器仍然要你自己点「下一步」，它只是把安装器启动起来并等它退出。
- 平台能不能跑这件事，现在是一张「要求表」加你本机的硬件算出来的结论，不是实测。

## License

MIT
名字说明：仓库叫 magnet.ai，代码里它管自己叫 Radar（终端里会打印 `Radar on http://127.0.0.1:8125`），是同一个东西，不用改。
