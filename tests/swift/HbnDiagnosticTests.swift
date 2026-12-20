// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Testing
@testable import anDropIdentity

@MainActor @Test func hbnMissingRoutePreservesOnlyAllowedDiagnosticFields() throws {
    let input: [String: Any] = [
        "event": "diagnostic", "detail": "huawei_incoming_rejected",
        "phase": "huawei_hbn_no_tcp_route", "address": "192.0.2.1",
        "deviceId": "private-device", "name": "private-name", "filename": "private-file"
    ]
    let event = try #require(DiagnosticsStore.sanitized(input))
    #expect(event.code == "huawei_incoming_rejected")
    #expect(event.phase == "huawei_hbn_no_tcp_route")
    let fields = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(event)) as? [String: Any])
    #expect(Set(fields.keys) == ["event", "time", "code", "phase"])
    var invalid = input
    invalid["phase"] = "private-phase"
    #expect(DiagnosticsStore.sanitized(invalid)?.phase == nil)
}
