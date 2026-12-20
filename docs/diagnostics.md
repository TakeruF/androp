# 诊断报告：开发者说明

简体中文 · [English](diagnostics.en.md)

此功能从 1.0.1（10006）开发构建引入，随 1.1.0 首次公开发布。失败通知和设置可导出结构化 JSON 报告，并通过系统邮件共享服务创建带附件的反馈草稿。用户自行检查、补充和发送；应用没有自动上传日志的入口。

## 1.4.0-beta（14026）如何反馈

正常收发即可。点击菜单栏的纸飞机或打开设置，选择 **日志与反馈…**。即使没有找到手机也可以使用。发送窗口里的 **日志…** 也能打开相同页面。要单独反馈一笔传输，请在 **最近传输 → 显示全部传输…** 选择记录，点 **查看日志**。

**新建邮件并附上日志…** 会打开收件人为 support@takeruf.com 的草稿，检查后由你决定是否发送。使用网页邮箱时，可以把 JSON 文件直接拖入邮件，或点 **复制文件**。点 **保存到下载** 会在 **下载 → anDrop Logs** 中创建副本并在访达中选中，不会覆盖已有文件。

通用报告包含最多 300 条近期事件，找不到设备时也能导出。`recentTransfer` 是其中最近一笔传输的相关信息，可能属于另一台设备。只有针对单笔传输的报告包含 `selectedTransfer`。两种反馈文件均不包含运行应用名单、蓝牙原始数据、周边设备名称或旧版测试结果。

- 格式 2 会在可用时记录 Mac 型号代码。`capturedHost` 是传输时的主机信息，顶层版本号是导出时的版本。旧快照可能没有这些字段。
- 按尝试序号比较 `lanStep`、`lanOutcome`。蓝牙读取、局域网协商、控制消息确认、下载、有效回执分别记录。只有已知 HTTP 状态才记录 `httpStatus`。常规接收时缺少最后的确认帧并不单独判为失败。
- 对比 `bluetooth` 和 `offer` 的 `declaredMIME`。`previewType` 表示声明的预览类型，无法确认手机是否已显示预览。未知格式统一记为 `other`。
- `elapsedMs` 从 Mac 观察到的首个事件起算，使用系统运行时间。进度包括大小区间、整数百分比、距上次有效进展的时间和最长间隔。每跨过一个 10% 分段、间隔 30 秒后再次收到进度或阶段变化时记录。`idleMs` 来自传输引擎本身的超时计时。写入 100% 不代表对方已保存。毫秒计数最多为 24 小时，不能反映手机内部耗时。
- 展开 **补充手机信息**，填写型号和系统版本后点击 **更新日志**。新文件将包含手动填写的 `reportedPhone`，不修改原快照或已经另存的副本。请勿填写姓名、地址、账号或设备标识。

### 如何阅读格式 3 的反馈日志

- 在同一次应用运行中，用 `run` 和 `offsetMs` 对齐蓝牙、局域网和传输事件。重新启动应用后计时归零，睡眠时间不计入。单笔传输的耗时仍看 `elapsedMs`。旧记录可能没有这些字段。
- 通用报告的 `currentHostState` 包括蓝牙、Wi-Fi 电源、保存文件夹、接收程序冲突、引擎、接收开关、睡眠和广播状态。状态变化时也会记录 `host_state`。Wi-Fi 开启不能证明网络可达，检测到其他接收程序也不能确定它就是失败原因。
- 单笔报告的 `events` 仅包含所选传输。另列的 `surroundings` 可包含开始前 120 秒内最多 32 条观察记录，加上传输期间的观察记录，共不超过 48 条。周围信号可能来自其他设备，只有传输标识可以关联同一笔操作。
- 通用报告的 `outcomes` 概括最近最多 12 笔已结束的传输。当方向、已知品牌、文件数量及完整的已识别文件类型集合相同时，`comparison` 给出一笔成功与一笔失败的阶段记录首次出现差异的位置。不能据此断定属于同一台手机或确定原因。历史记录中导出的单笔报告只汇总该笔操作。
- 有相应证据时，`failureKind` 可区分权限不足、拒绝连接、对方拒绝、超时、服务忙、端口占用、地址不可用、网络异常、TLS 或协议错误、连接中断、存储和读写错误。需结合阶段和尝试序号判断。某次尝试失败后仍有可能成功。字段缺失或为 `other` 表示原因尚不明确。

## 14026 版的小米、vivo 和荣耀

### 小米互传 Lyra

两端连入同一可信 Wi-Fi。使用普通收发入口，按传输方向和时间查找日志。此版本不切换网络，不需要扫码、登录小米账号或授予定位权限。目前仅在本机模拟环境中验证了收发流程，尚未在小米、REDMI 或 POCO 实机上测试。

- **Mac 发送**　打开接收方列表时，anDrop 会发出 mDNS 查询，最多监听 20 秒。`lan_lyra_share_wlan` 或 `lan_lyra_ipv6_share_wlan` 表示同一条 TXT 记录包含分享标志、WLAN 标志和端口。候选还需通过来源地址、记录格式和有效期检查。请选标有**局域网 · 身份未验证**的设备。`lyra_kcp` 显示 `missing` 时请重新打开列表并再次选择。
- **Mac 接收**　关闭发送列表、开启接收并选择**所有人**。`lan_lyra_no_route` 表示没有唯一可用的专用 IPv4 网络。`lan_lyra_listener_failed` 表示监听或发布服务出错。`lan_lyra_advertising` 表示 Mac 已在本地发布服务，手机是否看得到仍需核实。`lan_lyra_incoming` 表示收到了符合初始格式的连接请求。

对照 `lanStep` 和 `lanOutcome` 查看传输停在哪一步。阶段开始时记录 `start`，后续阶段或结果才能说明进展。

| 阶段 | 含义 |
| --- | --- |
| `lyra_kcp`、`lyra_sync` | 准备局域网 UDP 连接，交换设备能力 |
| `lyra_negotiate`、`lyra_key_agree`、`lyra_service` | 协商服务和会话密钥，请求互传服务 |
| `lyra_proxy`、`lyra_channel`、`lyra_express` | 准备控制通道和 TCP 文件连接 |
| `file_offer`、`approval`、`lyra_stream` | 交换文件信息、等待确认、传输文件内容 |
| `lyra_save`、`receipt` | 接收端保存文件，双方交换完成回执 |

Mac 接收时，等待完成请求、保存文件、回复对方分开处理。若 `lyra_save` 为 `ok` 但 `receipt` 失败，请先核对保存文件夹再重试。每次接收都需确认，传输不会建立信任。日志不含名称、文件内容、地址、发现标识、原始消息或密钥。

### 互传联盟、vivo 和荣耀

- 互传联盟的蓝牙检查与 Lyra 分开记录。若小米或荣耀设备仅提供 `9955`、没有 `9999`，`service_9955` 显示 `direct_only`。Mac 在读取 `9954` 之前停止，避免触发 Wi-Fi 直连待机。vivo、iQOO 和 JOVI 可能在读取后出现 `read_9954` 和 `direct_only`。两种情况都不会写入 `9953` 或发送文件。同一蓝牙连接上的 `service_9999` 显示 `ok`，表示可以尝试 OShare 局域网发送。
- 只有接收范围为「所有人」且普通发送列表打开时，Mac 才会主动搜索 vivo 和荣耀设备。以 `search_failed` 结尾表示本机搜索失败。发现记录不含地址、临时标识、令牌或原始报文，也不能证明认证或文件传输成功。
- **vivo**　`lan_vivo_search` 表示已发出电脑搜索请求。约 0.5 秒后，Mac 用同一临时标识和固定名称 **anDrop** 发送一次发现通知。`lan_vivo_probe` 表示已发出通知，`lan_vivo_probe_failed` 表示本机发送失败。`lan_vivo_probe_reply` 仅表示观察到带有探测标记的响应。它可能早于通知到达，无法确认由这次通知触发。手机和平板的响应可区分 `pcsuite`（办公套件）、`share_only`（仅互传）和 `pc_share`（两者都有）。
- **荣耀**　`lan_honor_search` 表示已发出 UDP 搜索请求，每隔 5 秒广播一次，最多 3 次。`lan_honor_peer` 表示匹配的响应中没有限制标记。检测到可见范围受限的响应（`lan_honor_limited`）或请求（`lan_honor_only_shared`），或手机正在通过普通 Wi-Fi 搜索接收方（`lan_honor_phone_search`）时，可追加最多 2 次广播，本轮搜索总计最长 25 秒。`lan_honor_scope_opened` 和 `lan_honor_scope_limited` 分别表示同一来源的限制标记消失或出现。没有标记也无法确定手机实际对谁可见。
- **荣耀 WLAN 类型**　手机的 `0` 可表示 5 GHz，`1` 可表示 2.4 GHz。频段未知时也可能默认使用其中任一值，无法据此确定实际频段。Mac 在 5 或 6 GHz 下广播 `0`，其他情况广播 `1`，不读取 Wi-Fi 名称（SSID）。
- **荣耀复查**　仅当同一局域网内的手机响应令牌匹配、WLAN 类型为 0 或 1 且未标记限制时，Mac 才向该来源地址单独发送一次 UDP 请求，每轮最多复查 4 个地址。热点类型 2 和 3 不参与复查。`lan_honor_recheck` 表示已发出请求，`lan_honor_rechecked` 表示收到匹配的响应，`lan_honor_recheck_failed` 表示本机复查失败，`lan_honor_recheck_timeout` 表示未能在期限内收到匹配的响应。同一轮搜索可能合并重复事件。
- **荣耀请求**　`lan_honor_listening` 表示开始监听。`lan_honor_phone_search` 表示收到普通 Wi-Fi 类型（0 或 1）的手机格式查询，手机可能正在搜索接收方。这无法证明手机可接收文件、已发出文件请求或有人同意接收。单独监听时不回复广播。首次认证（CCMP）尚未接通。
- **从荣耀手机查找 Mac**　在可信网络上关闭 Mac 发送列表，选择**所有人**。`honor_native_query` 表示收到符合条件的查找请求，`honor_native_review` 表示用户打开了通知。也可直接点纸飞机查看请求。请求在最后一次搜索后保留 15 秒。请先核对手机的 Wi-Fi 地址，再点**允许一次**。`honor_native_allowed` 记录这次允许，`honor_native_sent` 表示 Mac 已回复一次，内容包括名称 anDrop 和临时标识。手机是否显示 Mac 需要用户确认。
- `honor_native_contact` 表示 30 秒内有来自所选地址的 TCP 连接，无法据此验证手机身份。`honor_native_no_contact` 表示未等到该连接，`honor_native_stopped` 表示等待中断，`honor_native_expired` 表示选中的请求已失效。`honor_native_port_busy` 表示 TCP 5700 已被占用，Mac 没有回复。`lan_honor_port_busy` 表示 UDP 发现端口被占用。
- **首次请求**　收到连接后，Mac 在 1.5 秒内检查一条明文控制消息，最多 4096 字节。`honor_native_hello` 表示基本格式，`honor_native_hello_extended` 表示预期发给电脑的扩展格式，`honor_native_hello_extra` 表示还含有可选协商字段。`honor_native_silent` 表示在规定时间内未收到数据。`honor_native_unrecognized` 表示消息不完整或格式无法识别。对方没有发送数据就关闭连接时，记录可能停在 `honor_native_contact`。日志只记录类别。Mac 不回复 TCP 消息，在完成认证、登记设备或接收文件之前关闭连接。
- **自动核对**　`honor_native_origin_consistent` 表示搜索与首次请求中的公开标识一致，`honor_native_origin_unknown` 表示无法核对，`honor_native_origin_changed` 表示标识不同，已停止连接。标识可能变化，一致也不能证明身份。标识和摘要均不会写入日志。
- 发送列表依据小米的已知小端序型号代码、荣耀的 `0500` 或 vivo 的平板标志识别部分平板。图标不能证明设备身份或具体型号。
- **Mac → vivo / iQOO**　在可信 Wi-Fi 下选择「所有人」，打开「发送文件…」。请核对手机的 Wi-Fi 地址，设备名称和身份尚未验证。只有「请求连接…」按钮用于请求连接电脑，普通设备图标可能直接发送文件。连接请求使用固定名称 anDrop 和临时标识，不含文件名、内容或账号凭据。
- 只有连接候选时可能记录 `picker_connection_only`。`vivo_request_connecting` 表示开始连接，`vivo_request_sent` 表示 Mac 已写出请求，手机上是否出现提示仍需核实。收到匹配的回复后记录 `vivo_request_accepted` 或 `vivo_request_declined`，随后断开，不执行配对或文件传输。`vivo_request_no_reply` 表示发出后 35 秒内未收到回复。请从设备列表下方导出常规日志。
- 发送列表中出现 `lan_vivo_port_busy` 表示 UDP 2200 已被占用。接收时 `vivo_native_port_busy` 也表示本机端口被占用。如果 Mac 上同时开着 vivo 办公套件，可以在传输结束后退出该应用，再重新打开设备列表或让手机搜索一次。
- `vivo_native_query` 表示收到查找电脑的互传请求。菜单项在最后一次请求后保留 15 秒。点击**允许一次**才会回复。`vivo_native_waiting` 表示开始等待首次 TCP 请求，最长 30 秒。`vivo_native_request_port` 和 `vivo_native_request_no_port` 表示地址和发现标识匹配。连续接收时每次都要重新选择。
- **vivo 端口**　默认使用 8080。仅当所选手机在有效请求中明确指定 8081 至 8084 中的某个端口时，Mac 才改用该端口，并记录 `vivo_native_alternate_port`，不记录实际端口号。不支持的端口会触发 `vivo_native_unsupported_port`。Mac 不尝试其他端口。
- `vivo_native_connecting` 表示开始通过加密连接查看发送请求。请在传输日志中依次查看 `websocket`、`version`、`file_offer` 和 `approval`。等待确认时手机取消记为 `cancelled`，Mac 拒绝记为 `declined`。其他中断也可能记录为 `cancelled`。确认后，HTTPS 下载必须使用与首次 WSS 连接相同的地址、端口和 TLS 证书。Mac 会按已确认的文件清单检查 ZIP。Mac 在校验和保存期间保持下载连接，`receipt` 单独记录手机的回执。HTTPS 下载完整结束后，即使控制连接正常关闭，Mac 也会继续校验，只有通过校验并成功保存才会显示完成。缺少回执时请先检查已保存的文件。手机身份和实机兼容性仍待验证。
- `archive` 阶段的 `manifest_mismatch` 表示压缩包与已确认的清单不一致，`name_rejected` 表示无法安全确定文件名。照片或文档在 ZIP 中可能只有 MediaStore 编号，也可能在编号后附带显示名称。附带的名称必须与已确认的文件名完全一致。Mac 只按已确认的顺序、大小和文件名保存，不会打开或记录手机上的 URI。
- 发送列表打开时，`ble_vivo_apple_on` 和 `ble_vivo_apple_off` 仅指观察到 vivo 的 iOS 互传服务及其开关位。已兼容中国版 X300 Pro 的额外广播标志，不记录摇动或传输场景。无法据此确定该信号来自正在尝试的手机，也无法证明局域网可用。

## 14025 版的华为分享发现记录

`huawei_legacy_query_seq` 表示发出的旧格式查询包含序号。`huawei_nearby_coap_non` 表示收到符合条件的 Nearby 非确认型报文。当手机也在搜索设备且响应中没有 `coapUri` 时，Mac 仅在核对已到达的 TCP 连接来源时使用匹配的响应。这条响应不会添加发送目标、批准文件或确定系统版本。

测试版仅在通过本地子网和 SHARE 能力检查后，才接受 UDP 5684 上的华为 Nearby `bType=3` 消息。`huawei_nearby_coap_seen` 表示收到匹配消息，`huawei_nearby_coap_sent` 表示已提交查询或回复。两者均不能证明对方收到消息，也不能证明鸿蒙 4.2 及以下版本可完成认证或文件传输。

`huawei_nearby_coap_publish` 表示已提交接收广播。若 TCP 连接先到，`huawei_nearby_coap_check` 表示已向该来源查询，`huawei_nearby_coap_confirmed` 表示 350 毫秒内收到了匹配的发现响应。还需单独检查后续的认证和文件接收结果。

### 日常收发

仅厂商测试版（`VENDOR_BETA`）记录华为分享发送时实际选用的候选格式，且须在发送进程启动连接流程后观测到有效阶段。`huawei_send_current` 表示现行格式，`huawei_send_legacy_seq` 表示带有效序号的旧版 NON（`bType=0`），`huawei_send_legacy_other` 表示其他旧格式。请用同一传输 ID（`events[].transfer`）的事件核对最终状态。若仅收发了发现报文，或代码缺失、相互矛盾，所选格式未知。这些代码无法确定系统版本，也不能证明连接成功、用户已在手机界面确认或鸿蒙 4.2 实机兼容。

- `picker_started`、`picker_found`、`picker_empty`、`picker_hidden` 和 `picker_ended` 记录发送窗口打开、有可选设备、没有设备、设备均被隐藏和窗口关闭。后两种列表状态在导出或关闭时记录，无法据此识别某一台手机。

- 开启接收并处于空闲状态时，测试版持续观察华为分享蓝牙信号，合并重复通知，每 120 秒刷新一次。传输、睡眠和正常发送窗口优先。观察本身不会连接手机或写入数据。可查看 `ble_nearby_listening`、`ble_nearby_listen_failed`、`ble_nearby_listen_end` 和 `ble_failure_*`。
- 识别到分享业务头，或在 8 秒内关联到同一外设的业务头后，`bleShape` 按顺序记录来源、类别、长度及各字段的标签编号和长度。无法识别的外层结构仅记类别和长度等信息。每个扫描器每分钟最多记录 12 种结构。`complete` 仅代表字段边界完整。
- `coapShape` 记录局域网内华为 `device_discover` 消息的选项编号、长度和顺序、正文长度及最多 24 个已知的顶层字段标签。未知标签统一为 `other`。不支持的选项或无效正文可能使列表为空。每分钟最多记录 6 种结构。两类结构均不记录字段值。
- `ble_nearby_adva`、`ble_nearby_advb` 和 `ble_nearby_name` 分别表示识别到业务广播、响应字段和可用名称。`ble_nearby_pair` 表示同一通知中同时收到两部分。`ble_nearby_pair_split` 表示同一外设在一秒内分两次发来这两部分。
- `ble_nearby_companion` 表示同一外设的完整通知及 20 字节配套广播相隔不超过 8 秒。`ble_nearby_v4` 和 `ble_nearby_v5` 只表示广播协议版本。`ble_nearby_no_ble` 表示广播中标记为不可通过蓝牙连接。不能据此推断系统版本、认证或传输成功。

### 常规发送窗口

仅有发送信号且没有其他接收方时会单独提示。手机打开分享页面后可能正在发送广播。要测试手机接收，请退出手机发送页面并保持华为分享开启。

启动 anDrop Beta 后打开手机自带分享页面。两端保持解锁、打开蓝牙并连接同一可信 Wi-Fi。等待约 20 秒仍未找到对方时，直接打开 **日志与反馈…**。

- `huawei_legacy_query` 和 `huawei_legacy_reply` 表示引擎已将旧格式的查询或回复交给本机网络模块，无法据此确认对端已收到。
- `huawei_legacy_peer` 表示 Mac 在查找设备时收到了符合条件的局域网报文。同一设备同时发来两种格式时，优先使用当前格式。`huawei_legacy_filtered` 表示业务类型为 0 或缺失，且设备类型、模式或 SHARE 能力不符合要求。`huawei_other_source_port` 代表发现端口上收到来自其他端口的流量。这些记录可能来自不同设备。
- `ble_fe35_manufacturer` 表示一次蓝牙回调中同时出现了 FE35 服务数据和 0x027D 厂商字段。`ble_fe35_service_data` 表示常规服务列表过滤会漏掉这条广播。`ble_nearby_split` 表示同一外设的两次回调在一秒内分别出现了相关字段。
- `ble_nearby_company_only` 表示没有 FE35，仅厂商字段就包含完整的分享角色。`ble_nearby_service_adva` 表示 FE35 服务数据本身就包含分享角色。两者均按方向检查位掩码。华为图标仅表示近期出现接收广播，能点击的设备名称才是可用目标。
- `ble_nearby_hash_shape` 表示在同一次回调或同一外设间隔不到一秒的回调中出现符合长度与类型的附加字段。不会保存哈希值，也不据此认证。`ble_nearby_connectable` 和 `ble_nearby_nonconnectable` 记录系统报告的蓝牙可连接标志。未报告时保持未知，均不会自动连接。
- `ble_nearby_sender` 和 `ble_nearby_receiver` 分别表示可能的发送方和接收方。打开设备列表时，`huawei_nearby_announce` 表示 Mac 已将局域网公告或查询交给本机网络模块。无法据此确认手机型号、系统版本或是否能传输。
- `huawei_query_only` 表示手机或平板查询包含 SHARE 标志、回复地址与来源一致，但未提供服务数据。Mac 可以回复并核对来访连接的来源，不能仅凭该地址主动发送文件。
- `huawei_standard_auth` 表示对方请求了标准认证，Mac 在回复前停止。`huawei_other_session` 表示收到其他不支持的会话。若无传输记录，请导出通用报告。发送失败时可查看最后阶段 `huawei_opening`、`huawei_capabilities`、`huawei_public_key`、`huawei_key_challenge` 或 `huawei_offer`。

根据[华为对 4.x 及以下版本的说明](https://consumer.huawei.com/cn/support/content/zh-cn00410279/)，请打开华为分享。旧版可能没有“所有人可见”选项。旧版 Nearby 认证和 WLAN 直连尚未接入。[DTCP 传输测试](../scripts/research/huawei-nearby.md)使用本机连接。

## 14007 版的华为分享大小确认

如果通过校验的完整文件清单合计与初次请求的大小不一致，Mac 会再次询问是否接收，受信任设备也需要确认。Mac 最多等待 25 秒，发送端可能提前断开连接。清单尚未收齐时，如果合计已经超过允许的大小，接收就会停止。

请对照同一次传输的 `huawei_size_review` 和最终状态。`accepted` 表示用户已确认新的总大小，`complete` 才表示传输完成。文件清单校验失败时，`huawei_receive_failed` 也可能在 `receive_metadata` 阶段记录相同的字段。`sizeRelation` 描述清单合计相对初次申报的大小关系。`metadataCount` 和 `metadataComplete` 表示已收到的不同文件编号数量以及是否收齐。`sizeDeltaBucket` 用 1 KiB、1 MiB 和 10 MiB 划分差值的绝对值区间。`reviewOutcome` 记录询问、决定、超时或停止原因。这些字段不包含精确的总大小、文件名或确认令牌。

## 字段与采集边界

- `appVersion`、`macOS`、`architecture`：生成报告时的应用版本、Mac 系统版本与架构。
- `events`：时间、传输方向、状态、阶段、允许的错误代码／异常类型及 errno。未导出任意原始错误文本或协议消息。
- 使用 OShare 发送时，如果连续两分钟没有进展，会先记录 `send_idle_timeout`，再记录 `send_failed`。根据阶段可区分等待下载、写入停滞（`transferring`）和未收到接收确认（`confirming`）。写入完成不代表对方已保存文件。
- 从 14005 测试版起，局域网发送会忽略 ZIP 内容尚未写完时收到的成功通知（`send_status_early`）、类型不是整数的状态（`send_status_invalid_type`），以及任务编号缺失或不符的状态（`send_status_wrong_task`）。每次发送时每种原因最多记录一次。这些通知不会重置计时器，之后收到有效确认仍可完成传输。
- 下列旧版专用测试代码适用于历史诊断版本。当前用户版没有独立测试入口。
- 开发版的互传测试记录固定阶段。`union_*` 表示系统互传候选的选择与连接。`union_ready` 停在 Wi-Fi 直连交接之前。`union_lan_complete` 表示备用局域网路径完成下载并得到对端确认。`trial_*` 表示辅助应用通信或测试状态。只有 `trial_verified` 表示辅助应用测试文件往返校验成功，该结果不代表系统互传兼容。
- 14004 版互传测试新增内置 PDF 和图片样本。`sample=` 表示所选样本，包括混合文件的先后顺序。`union_lan_thumbnail` 表示收到所选手机的预览请求。是否显示缩略图、相册能否找到接收的图片仍需在手机上核对。
- 从 14003 测试版起，**连接测试**显示实际观察到的阶段，并注明未进行认证和传输。vivo 可选择仅回复指定手机的电脑互传查询，再等待最多 30 秒，检查首次 TCP 请求。`no_tcp` 表示回复后未等到指定手机连接。`request_no_port` 和 `request_port` 均表示收到与查询标识相符的互传请求。应用不会连接其中指定的端口，标识匹配也不能证明设备身份。
- **互传测试**结束或停止后可复制构建号、最后尝试的阶段和最多 16 个步骤代码。结果不含名称、地址、会话标识或配对信息。若下载后未收到回执，请先检查手机上的文件再重试。
- 系统互传查找中，`union_none` 表示应用未收到匹配信号，`union_incomplete` 表示同一次通知中缺少数据，`union_format` 表示格式不支持。`union_no_name`、`union_duplicate`、`union_changed`、`union_lab_seen` 分别表示名称不可读、同品牌同名、设备信息发生变化或发现测试信号。`union_overflow` 表示超过查找上限。`union_bluetooth_off` 和 `union_bluetooth_denied` 区分蓝牙关闭与访问被拒绝。结果概括本轮查找中的观察，不能确定来自哪台手机。`trial_local_*` 仅用于开发时的离线测试。
- `discovery` — 选择接收方时，每种扫描结果在同一轮中最多记录一次。若最后一次传输之后有新扫描，设置中的通用报告会包含近期事件。单独打开某项失败记录仍显示对应快照。下列扫描信号记录时间和固定分类。额外的结构记录见上方格式 3 的说明。 `ble_scan_started`, `ble_scan_failed`, `ble_3333_receiver`, `ble_8181_receiver`, `ble_union_partial`, `ble_union_full`, `ble_union_xiaomi`. 同一次广播回调中包含一组 6 字节和 27 字节的数据且版本为 1 时，记录为完整。小米和 CatShare 类型还需校验重复标记。完整广播不代表可传输文件。
- 对于实验性的 OnePlus 和 realme 传输，`oshare_gatt_ready` 表示发现了所需特征，`oshare_gatt_mismatch` 表示在写入传输信息前停止。
- 在接收方列表中，`ble_xiaomi_fc66` 表示出现对应服务 UUID，`ble_xiaomi_fc66_data` 还要求服务数据非空，`ble_lyra_uuid_name` 表示第二个 UUID 和本地名称符合特定格式。`ble_honor_fcf8` 表示出现对应服务 UUID，`ble_honor_fcf8_name` 还要求本地名称符合特定格式。仅凭这些信号不会添加接收方。
- **检测局域网发现** 会被动监听最多 20 秒。请查看新通用报告中 `lan_check_finished` 之前的记录。如果该协议的监听通道全部不可用，`_denied` 表示访问被拒绝，`_port_busy` 表示端口被占用，`_unavailable` 表示其他错误或没有可用网络。如果仅部分通道受影响，对应的后缀分别为 `_partial_denied`、`_partial_busy` 和 `_partial`。报告会保留已收到的信号。未发现信号时无法判断设备是否支持。
  - 小米 Lyra 使用 `lan_lyra_query`、`lan_lyra_advertisement` 和 `lan_lyra_txt`。最后一种要求同一条 TXT 记录包含四个预期字段。对应的 IPv6 链路本地事件为 `lan_lyra_ipv6_query`、`lan_lyra_ipv6_advertisement` 和 `lan_lyra_ipv6_txt`。
  - 两种地址下的小米 TXT 记录都可能显示更具体的结果。`connect_info` 表示 AppData 含非零端口，`share_bitmap` 表示含共享标志，`share_service` 表示同时含共享标志和服务数据。后两项不要求含有端口。
  - vivo 使用 `lan_vivo_query` 表示一般搜索，`lan_vivo_pc_share_query` 表示 Android 端查找电脑互传服务的简短请求。收到请求不代表已建立连接。`lan_vivo_advertisement` 表示一般响应，`lan_vivo_pc_share` 表示响应中列出了 PC 分享服务。手机和平板的办公套件响应分别以 `lan_vivo_mobile_` 和 `lan_vivo_pad_` 开头，后缀为 `pcsuite` 或 `pc_share`。后者要求同时列出两种服务。
  - 荣耀手机格式的请求和响应分别为 `lan_honor_query` 和 `lan_honor_response`，Apple 格式为 `lan_honor_apple_query` 和 `lan_honor_apple_response`。
  - 信号也可能来自其他应用或电脑。检测无法确认设备身份、授权状态或文件传输能力。报告中不会包含此次检测获取的名称、地址或字段值。
- 接收网络协商仅保留 `networkMode`（`lan`／`direct`）及本次传输标识；连接尝试保留有界的 `attempt`（1–4）。连接错误缺少数字 errno 时，`connectionIssue` 可区分 `local_address_family_mismatch`、`multiple_socket_errors`、`interface_unavailable` 或 `errno_unavailable`。这些是固定诊断分类，不代表已确认某个网络或应用导致失败；不记录地址、网络接口名称或原始异常文本。初始 WebSocket 建立前，若 `ClientConnectorError` 包装的是缺少 errno 且无法分类的普通套接字错误，也使用已有的有界重试（十秒内最多四次）。已识别的地址族／接口错误、聚合套接字错误、权限、TLS／证书错误和 HTTP 拒绝仍立即失败；不会重放已建立的传输。
- `control_message.messageType`：只保留 WebSocket 帧的固定类型，如 `text`、`binary`、`close` 或 `error`。`control_action.protocolAction` 只保留 `wlanBandwidth`、`versionNegotiation`、`sendRequest`、`status`，其他动作归为 `other`；不保留消息正文。
- `receive_udp_probe_result` 记录 `probeResult`（`complete`／`partial`／`unavailable`）、`probeBytes`（0–524,288）、`probePackets`（0–262,144）与 `probeWaitMs`（0–10,000），说明测量样本及其等待时间，不含数据包内容或地址。接收端最多等待 300 毫秒取得样本，保留部分测量结果；若版本协商先到，则不等待 UDP 即响应。测量包缺失本身不说明发送端为何断开连接。
- `send_offer_fields.offerFields`、`offerKind`：只记录 BLE 网络协商中出现的允许字段名，以及 `lan_request`／`lan_accepted`／`lan_rejected`／`direct_request`／`reuse_request`／`other` 分类。字段名如 `ip`、`ssid`、`psk`、`key` 可以出现，但它们的值不会记录。未知字段名丢弃，不把远端自定义文本作为诊断字段。
- 错误类型进一步区分 `TypeError`、`UnicodeDecodeError`、`ConnectionTimeoutError`、`SocketTimeoutError`、`ClientConnectionResetError` 等固定类型；未知类型仍为 `OtherError`。这些分类用于区分协议帧处理、连接和读取超时，不自动判定 VPN 或其他互联软件是原因。
- Live Photo 接收转换只记录 `live_photo_converted`／`live_photo_conversion_failed` 固定结果代码，不记录文件名、路径、标识、图像、视频或原始转换错误。接收原文件保留，转换失败不会删除它们；转换结果代码也不等于已经在照片图库或其他手机上验证可播放。
- `context.fileTypes`、`fileCount`：扩展名分类与文件数量。未知扩展名归为 `other`，不导出原文件名。`fileTypesScope` 区分 `all_files`、`first_file_only`、`not_available`；多文件接收尚未取得完整文件列表时，不将首个文件当作全部类型。
- `peerBrand` 和 `peerKind` 分别表示品牌和设备类别，缺失时为 `unknown`。Lyra 记录中的 `Xiaomi` 表示使用小米互传服务，无法凭此区分小米、REDMI 和 POCO 的设备型号。
- `peerOS` 默认为 `not_provided_by_protocol`。仅当首次通过校验的下载请求带有可识别的 Dalvik 请求头时，才记录 Android 主版本（8–20），并且仅对六个已知完整型号值记录 `peerModel`。`peerPlatformSource=unverified_download_header` 表示此信息为对方自行声明，未经验证。不保存原始请求头、系统构建号或未知型号，不通过设备昵称或协议版本推测系统。
- 旧快照可能保留运行中的应用名称与软件包标识。14013 版不再收集这份名单。日常反馈文件中 `appsAtStart` 为空，`appsAtFailure` 不导出。
- `selectedTransfer` 为本次传输的随机标识。新快照只保留与该传输相关的最多 150 条记录。旧失败快照可能包含相近时间的其他传输事件。

用户 Application Support 下的 anDrop/Diagnostics 保留 300 条近期事件、20 份成功快照、20 份失败快照和 10 份导出报告。测试版另保留最近 20 次连接测试和 20 次互传测试。目录权限为 0700，文件为 0600。清除传输记录不会删除诊断文件，可通过 **在访达中显示** 自行管理。导出不包含旧状态文件。早期记录请参考 `detailedLogAvailable`。

邮件草稿提示补充方向、能否发现、实际结果和手机信息。用户检查后自行发送。只有手动保存的副本会写入“下载”，应用不会自动清理这些副本。

旧报告可能包含 `live_photo_imported`／`live_photo_import_failed`。当前接收仅保存 `.pvt` 文件，不自动导入“照片”。OShare ZIP 转换成功后删除传输压缩包，清理失败仅记录 `live_photo_cleanup_failed`，不含路径或原始错误文本。
