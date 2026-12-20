// SPDX-License-Identifier: GPL-3.0-only
// The generic radio test uses FFF0. The separate discovery experiment
// uses one fixed FCF8 Lab record. Neither registers a GATT service.
import CoreBluetooth
import Foundation

struct AdvertisingFixture: Encodable {
    let ids: [CBUUID]
    let name: String

    var dictionary: [String: Any] {
        [CBAdvertisementDataServiceUUIDsKey: ids, CBAdvertisementDataLocalNameKey: name]
    }

    private enum CodingKeys: String, CodingKey { case uuids, name }

    func encode(to encoder: Encoder) throws {
        var fields = encoder.container(keyedBy: CodingKeys.self)
        let uuids = ids.map { id in
            id.data.count == 2 ? id.uuidString : id.data.map { String(format: "%02x", $0) }.joined()
        }
        try fields.encode(uuids, forKey: .uuids)
        try fields.encode(name, forKey: .name)
    }
}

struct Fixtures: Encodable {
    let xiaomi: [AdvertisingFixture]
    let honor: AdvertisingFixture
    #if !RADIO_APP
    let honorMobile = AdvertisingFixture.honorDiscovery
    #endif

    var samples: [AdvertisingFixture] { xiaomi + [honor] }

    static func make() -> Fixtures {
        #if RADIO_APP
        let lyraService = "FFF0", nameService = "FFF0"
        #else
        let lyraService = "FC66", nameService = "FCF8"
        #endif
        let control: [UInt8] = [0x7f, 0x04, 0x17, 0x01, 0x41, 0x42, 0x4c, 0x61, 0x62]
        let fixture = AdvertisingFixture(ids: [CBUUID(string: nameService)],
                                         name: String(decoding: control, as: UTF8.self))
        precondition(fixture.name.utf8.elementsEqual(control))
        return Fixtures(xiaomi: [lyra(Array(1...9), service: lyraService),
                                 lyra(Array(1...18), service: lyraService)], honor: fixture)
    }

    private static func lyra(_ payload: [UInt8], service: String) -> AdvertisingFixture {
        let split = payload.count > 15
        let name = split ? Data(payload.dropFirst(15)).base64EncodedString() : "Lab"
        let n = split ? name.utf8.count : payload.count
        precondition(16 + name.utf8.count <= 20)
        var block = Data(payload.prefix(15))
        block.append(Data(repeating: 0, count: 15 - block.count))
        block.append(UInt8(n << 3) | (split ? 1 : 0))
        return AdvertisingFixture(ids: [CBUUID(string: service), CBUUID(data: block)], name: name)
    }

    func verifiedJSON() throws -> Data {
        var checks = samples
        #if !RADIO_APP
        checks.append(honorMobile)
        #endif
        for sample in checks {
            let ad = sample.dictionary
            guard let ids = ad[CBAdvertisementDataServiceUUIDsKey] as? [CBUUID],
                  let localName = ad[CBAdvertisementDataLocalNameKey] as? String,
                  ad.count == 2, localName == sample.name,
                  ids == sample.ids
            else { preconditionFailure("CoreBluetooth fixture did not round-trip") }
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return try encoder.encode(self)
    }
}

extension AdvertisingFixture {
    static var honorDiscovery: Self {
        let control: [UInt8] = [0x7f, 4, 0x12, 1, 0x41, 0x42, 0x4c, 0x61, 0x62]
        return Self(ids: [CBUUID(string: "FCF8")], name: String(decoding: control, as: UTF8.self))
    }
}

#if (!RADIO_APP && !HONOR_DISCOVERY) || FIXTURE_TEST
@main
enum OfflineOnly {
    static func main() throws {
        print(String(decoding: try Fixtures.make().verifiedJSON(), as: UTF8.self))
    }
}
#endif
