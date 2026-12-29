# 诊断报告：开发者说明

简体中文 · [English](diagnostics.en.md)

此功能从 1.0.1（10006）开发构建引入，随 1.1.0 首次公开发布。失败通知和设置可导出结构化 JSON 报告，并通过系统邮件共享服务创建带附件的反馈草稿。用户自行检查、补充和发送；应用没有自动上传日志的入口。

## 字段与采集边界

### 完整诊断

打开**一键开启全部诊断**后，同一个 JSON 附件将包含 `developer` 字段。`trace` 保留本次记录的事件、相对时间、设备名称和蓝牙 UUID，`devices` 汇总设备信息。`stages` 来自所选任务的实际记录，`environment` 包含 Mac、引擎、蓝牙广播、蓝牙和 Wi-Fi 开关状态。如有 `failure`，它包含失败时的环境、截至失败时最多 150 条事件及之后 10 秒内最多 50 条事件。提前停止记录或立即预览时，后续事件可能较少。记录仅涵盖应用可见的事件，不包含原始数据包或文件内容。

在「设置 → 开发者」依次开启「开发者模式」「一键开启全部诊断」。两台设备请连接同一可信 Wi-Fi，在「传输」中临时将接收范围设为「所有人」。测试时保持设置窗口打开，结束后恢复原接收范围。

- **vivo / iQOO**　从手机发送时，先关闭 Mac 上的发送设备列表，在「互传」中搜索电脑。确认「传输」窗口中的地址与手机 Wi-Fi 详情一致后点「允许一次」，在手机上选择 Mac，再在 Mac 上确认接收。从 Mac 发送时，在手机「互传」中打开连接电脑页面，在 anDrop 中选择小文件并点选手机，在手机上确认。仅测试发现时，查看列表即可，无需点选。
- **HONOR**　接收方向可检查发现及首次认证请求，反向可搜索。不能完成首次认证或传输文件。
- **其他**　保持设置打开，通过原有分享菜单测试。用「标记操作」记录手机上的操作和弹窗。点击「停止记录」后选择「预览报告」，检查 ZIP 中的 JSON。

一键开启全部诊断时默认开启**记录原始通信数据**。可手动关闭，切换时会替换当前记录。如需保留，请先导出报告。详细报告为 ZIP，其中的 JSON 可能包含附近设备的名称、标识、IP 地址、端口、文件名、大小、部分蓝牙广播和控制字段、错误调用栈及网络接口信息。该功能不保存传输的文件内容，不导出已识别的密码、密钥或认证令牌。请检查预览，确认可以分享后再手动发送。详细记录最多 10 分钟，达到条数或约 4 MiB 的通信记录上限、关闭设置时提前停止。开始厂商测试可能向局域网发送发现请求。允许一次前请核对手机的 Wi-Fi 地址。

### vivo / iQOO 发送设备列表

如果列表中没有手机，请查看本次搜索的常规报告。`lan_vivo_mobile_pcsuite` 表示收到了手机的 PC 套件广播。`lan_vivo_compat_*` 表示按兼容方式处理的字段，`lan_vivo_drop_*` 表示未采用该响应的原因。`lan_vivo_withdrawn` 表示设备已从候选列表撤下。

比较 `lan_vivo_candidates_N` 和 `lan_vivo_ui_N`，前者是引擎中的候选数，后者是界面筛选后可供选择的数量。两者均为 0 到 8。`lan_vivo_ui_busy` 等状态说明界面未采用该列表的原因。搜索期间重复的事件会合并。这些新事件只记录固定分类和数量。

### 常规字段

- `appVersion`、`macOS`、`architecture`：生成报告时的应用版本、Mac 系统版本与架构。
- `events`：时间、传输方向、状态、阶段、允许的错误代码／异常类型及 errno。未导出任意原始错误文本或协议消息。
- 接收网络协商仅保留 `networkMode`（`lan`／`direct`）及本次传输标识；连接尝试保留有界的 `attempt`（1–4）。连接错误缺少数字 errno 时，`connectionIssue` 可区分 `local_address_family_mismatch`、`multiple_socket_errors`、`interface_unavailable` 或 `errno_unavailable`。这些是固定诊断分类，不代表已确认某个网络或应用导致失败；不记录地址、网络接口名称或原始异常文本。初始 WebSocket 建立前，若 `ClientConnectorError` 包装的是缺少 errno 且无法分类的普通套接字错误，也使用已有的有界重试（十秒内最多四次）。已识别的地址族／接口错误、聚合套接字错误、权限、TLS／证书错误和 HTTP 拒绝仍立即失败；不会重放已建立的传输。
- `control_message.messageType`：只保留 WebSocket 帧的固定类型，如 `text`、`binary`、`close` 或 `error`。`control_action.protocolAction` 只保留 `wlanBandwidth`、`versionNegotiation`、`sendRequest`、`status`，其他动作归为 `other`；不保留消息正文。
- `receive_udp_probe_result` 记录 `probeResult`（`complete`／`partial`／`unavailable`）、`probeBytes`（0–524,288）、`probePackets`（0–262,144）与 `probeWaitMs`（0–10,000），说明测量样本及其等待时间，不含数据包内容或地址。接收端最多等待 300 毫秒取得样本，保留部分测量结果；若版本协商先到，则不等待 UDP 即响应。测量包缺失本身不说明发送端为何断开连接。
- `send_offer_fields.offerFields`、`offerKind`：只记录 BLE 网络协商中出现的允许字段名，以及 `lan_request`／`lan_accepted`／`lan_rejected`／`direct_request`／`reuse_request`／`other` 分类。字段名如 `ip`、`ssid`、`psk`、`key` 可以出现，但它们的值不会记录。未知字段名丢弃，不把远端自定义文本作为诊断字段。
- 错误类型进一步区分 `TypeError`、`UnicodeDecodeError`、`ConnectionTimeoutError`、`SocketTimeoutError`、`ClientConnectionResetError` 等固定类型；未知类型仍为 `OtherError`。这些分类用于区分协议帧处理、连接和读取超时，不自动判定 VPN 或其他互联软件是原因。
- Live Photo 接收转换只记录 `live_photo_converted`／`live_photo_conversion_failed` 固定结果代码，不记录文件名、路径、标识、图像、视频或原始转换错误。接收原文件保留，转换失败不会删除它们；转换结果代码也不等于已经在照片图库或其他手机上验证可播放。
- `context.fileTypes`、`fileCount`：扩展名分类与文件数量。未知扩展名归为 `other`，不导出原文件名。`fileTypesScope` 区分 `all_files`、`first_file_only`、`not_available`；多文件接收尚未取得完整文件列表时，不将首个文件当作全部类型。
- `peerBrand`、`peerKind`：协议提供的厂商与手机／平板分类；没有数据时为 `unknown`。
- **`peerOS` 固定为 `not_provided_by_protocol`**：当前互传通信没有提供对方 Android／ColorOS 等系统的版本。协议版本不是系统版本，不可用于推断。面向用户的邮件模板请求填写“接收端系统及版本（如知道请填写）”，不在设置说明中展示此实现限制。
- `appsAtStart`、`appsAtFailure`：宿主首次观察到本次传输及失败时，Mac 上运行的应用名称和 bundle ID。使用 NSWorkspace 的应用列表，排除 activationPolicy 为 prohibited 的后台进程；这不是完整进程清单，不含命令行、可执行路径或窗口标题。同名同标识去重，最多 200 项。若首次观察就是失败，两个采样时点可能一致。
- `selectedTransfer`：单次传输的随机标识，不是设备身份。普通报告不含信任标识、设备名称、文件名／内容、网络地址或密钥。失败快照也可能包含附近时间其他传输的已过滤事件，但不包含它们的设备信息或应用采样。

应用仅导出新建的结构化诊断报告，不附加旧的 status／last-transfer／last-protocol 原始文件。保留最近 300 条事件、20 次失败快照与 10 份导出报告；目录权限 0700、报告文件权限 0600。文件位于用户 Application Support 下的 anDrop/Diagnostics。清除传输历史不会清除诊断目录；可从诊断界面的访达入口自行管理。更早或旧版本的失败可能没有日志，`detailedLogAvailable` 会明确标记。

邮件模板包含问题与复现步骤、预期结果、接收端设备型号、系统及版本、VPN／手机互联类应用使用情况。自动附件包含运行应用清单，因此界面与邮件都要求发送前检查。邮件服务不可用时保留报告，并提示手动附加到发给 support@takeruf.com 的邮件。

旧报告可能包含 `live_photo_imported`／`live_photo_import_failed`。当前接收仅保存 `.pvt` 文件，不自动导入“照片”。OShare ZIP 转换成功后删除传输压缩包，清理失败仅记录 `live_photo_cleanup_failed`，不含路径或原始错误文本。
