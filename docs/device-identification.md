# 设备厂商与型号识别

简体中文 · [English](device-identification.en.md)

调查：2026-10-16，已有OPPO Find X9 Pro，中国ColorOS17/Android17、分享服务17.2.36；后续被动试验含同分享／账号名的OPPO平板。0.1.1已将观测品牌与大类用于候选UI。

## 开发版的品牌提示（2026-12-14）

以下规则基于[互传应用分析](../scripts/research/lan-compatibility.md)和模拟广播。实机证据仅限下方原有的 OPPO 记录。应用不会根据分享名称选择图标，也不会据此信任设备或允许发送。

| 广播格式 | 显示规则 |
| --- | --- |
| OShare 接收端格式 11 | 3333 的标志位与 `0x18` 相与后，`0x08` 表示 OPPO，`0x10` 表示 realme。8181 的 `0x08` 提示 OnePlus。 |
| OShare 6667 | 同时收到首字节为十进制 17 的 24 字节 6666 和 20 字节 6667 时，将 6666 末字节与 `0x1c` 相与。4、8、16 分别提示 OPPO、OnePlus、realme。 |
| 完整 Union UUID，同次回调中各有一条 6 字节记录和一条版本 1 的 27 字节记录 | 短记录服务数据键的低字节按十进制读取。10、11、42 分别提示 OPPO、realme、OnePlus，20、21、22 分别提示 vivo、iQOO、JOVI，140 提示 HONOR。部分 iQOO 版本也使用 20。 |
| 小米互传 5.5 | 30 至 39（不含 32）还需两字节标记一致。仅 31 配合响应键 `2210` 或 `0A0F` 时分别提示 REDMI 或 POCO。共用或未知的键如 `2410`、`FFFF` 仍显示小米。 |

符合条件的 OnePlus 8181 格式 11 接收广播带有 3334 名称时，可显示为可选设备。带 realme 标志的 3333 格式 8 接收广播使用稳定的发现标识。选择这两种实验性接收端后，anDrop 先检查 9999 服务是否具备所需的读取、写入和通知特征，再发出传输请求。匹配服务不能证明设备身份。两种路径尚未经过实机传输验证。

不完整的 8181、单独发现的 6667 和 Union 信号只在没有接收方时临时显示图标。同一条广播中的品牌信息冲突时不显示具体品牌。[诊断工具](../scripts/research/union-mac/README.md)可显示更多扫描信息。

## 1.4.0-beta（14006）中的可选下载信息

选择接收方后，首次通过校验的局域网下载请求可能带有 Dalvik User-Agent。诊断事件 `peer_platform` 仅保留 Android 8 至 20 范围内的主版本，以及完全匹配的型号值 `PLG110`、`PD2224`、`V2219`、`I2501i`、`REDMI K90` 或 `Redmi K90`。Mac 不会单独请求这些信息，不保存原始请求头、系统构建号或未知型号。该信息来自对方的自报，不用于设备发现、身份验证、品牌识别或传输决策。

本地测试使用合成请求头，未验证哪些真机会提供。若在下载前失败，此方法无法取得型号或系统版本。测试者可以在[诊断报告](diagnostics.md)中选填手机型号和系统版本。

## 原始 OPPO 实测结果

| 信息 | 结果 | 限制 |
| --- | --- | --- |
| 分享显示名 | BLE Service Data3334可得 | 用户／账号标签，不证明型号或真实身份 |
| 品牌 | 连接前从3333 flags识别OPPO | 自报协议元数据，不是认证硬件身份 |
| 手机／平板 | 同时被动发现可区分 | 大类，不是具体产品型号 |
| 具体型号 | 此无线分享路径未取得 | 广播／状态响应无型号字段 |
| USB/ADB型号 | 可作本地诊断基准 | 不是正常无需连接发现方案 |

只读探针以已知显示名选设备，报告去掉名字和地址，不改设置、不发传输请求。3333为22 B、receiver role、format11、flags9 (`0x09`)，3334为不公开名字，无manufacturer-specific广告。此格式bit0x08为OPPO、0x10为realme、0x02为tablet，0x09仅OPPO位；另一轮无连接扫描重现，既有USB厂商字段亦一致。这是该格式发现，不保证其他品牌／未来版本通用。

临时BLE连接枚举并读9897，仅有key/pv/state/version，无型号／厂商，公钥不保留。标准180A、2A29、2A24均未出现，属于可选[Device Information Service](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/DIS_v1.2/out/en/index-en.html)。USB基准型号PLG110未在无线数据出现；不能凭知道测试机型号就给任意附近设备贴该型号。

## 同账号名的两个设备

后续同时观察phone flags9和tablet11 (`0x0B`)，同分享名、不同协议ID，均无local/peripheral name，未取得平板具体型号。macOS endpoint在观测期间改变而协议ID保持，旧按endpoint保留会短暂重复。0.1.1以已识别format11、非零12位hex ID聚合，重发现更新endpoint；不同ID即使同名也独立。仅证明此次稳定，不保证重置／账号／固件后终身稳定。

本地别名按该候选身份SHA256，未知格式退回endpoint。身份仅组织列表，不用来认证或跳过批准。

## 其他格式与产品含义

[CatShare发现实现](https://github.com/kmod-midori/CatShare/blob/067348d3d9207206e120b2afe2837c6101f73f41/app/src/main/java/moe/reimu/catshare/ShareActivity.kt)解另一种6 B记录，以service UUID带品牌码；[映射](https://github.com/kmod-midori/CatShare/blob/067348d3d9207206e120b2afe2837c6101f73f41/app/src/main/java/moe/reimu/catshare/utils/DeviceUtils.kt)含OPPO/realme/vivo/小米/OnePlus/魅族/Samsung/Lenovo，不含HONOR，未知应保留未知。这是参考，不是实机兼容性。本次手机使用3333/3334而非6 B格式，跨格式品牌位不可互换，一处品牌位在另一处可能是能力位。

UI使用圆形官方logo、phone/tablet角标、原分享名和可选Mac本地别名，无需预配对。未知／矛盾数据保留通用，不从名字或UUID猜。支持解析格式不等于所有厂商都实测。

精确型号需要支持协议显式字段、可选标准信息响应或独立验证机制。名字恰含产品名不可靠；其他vendor通道也许有更多信息，但尚未作为此应用传输前发现路径验证。不声称精确型号普遍不可能，只说明已查路径未提供。

不附厂商源码、真实名/地址/序列号/raw抓包；解析与身份测试用合成数据。
