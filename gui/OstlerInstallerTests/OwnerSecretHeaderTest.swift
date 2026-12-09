// OwnerSecretHeaderTest.swift
//
// CB137: pair-code mint and owner Refresh use the existing owner secret.
// GatewayClient sends X-Ostler-Owner on both requests, reads it at call time
// from ~/.ostler/secrets/owner_token, and sends nothing when it is unavailable.
// Source-shape guard in the style of PairingQRAutoShowTest.

import XCTest
@testable import OstlerInstaller

final class OwnerSecretHeaderTest: XCTestCase {

    private func loadGatewayClientSource() throws -> String {
        let url = try StringsCatalogueEmDashTest.repoFile(
            relative: "gui/OstlerInstaller/GatewayClient.swift"
        )
        return try String(contentsOf: url, encoding: .utf8)
    }

    func testMintAndRefreshSendOwnerHeader() throws {
        let src = try loadGatewayClientSource()
        XCTAssertTrue(
            src.contains(#"req.setValue(owner, forHTTPHeaderField: "X-Ostler-Owner")"#),
            "GatewayClient must send the owner secret on mint and Refresh (CB137)."
        )
        XCTAssertFalse(
            src.contains("if fresh {"),
            "The owner header must not be restricted to the POST mint; Refresh retrieves the live owner envelope."
        )
    }

    func testOwnerSecretPathIsTheInstallerFile() throws {
        let src = try loadGatewayClientSource()
        XCTAssertTrue(
            src.contains(#".ostler/secrets/owner_token"#),
            "The owner secret must be read from ~/.ostler/secrets/owner_token, not service_token."
        )
        XCTAssertFalse(
            src.contains("secrets/service_token"),
            "The owner gate must never read the service_token file (distinct credential)."
        )
    }

    func testMissingOwnerSecretFailsClosedBeforeEitherRequest() throws {
        let src = try loadGatewayClientSource()
        XCTAssertTrue(
            src.contains("owner = try Self.readOwnerSecret(from: ownerSecretURL)"),
            "Mint and Refresh must read the owner secret before URLSession sends anything."
        )
        XCTAssertTrue(
            src.contains("owner_secret_missing") && src.contains("owner_secret_empty"),
            "Missing and empty owner secrets must each be named, not silently sent."
        )
    }
}
