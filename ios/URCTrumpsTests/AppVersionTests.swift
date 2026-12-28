import Foundation
import Testing
@testable import URCTrumps

struct AppVersionTests {
    @Test func theVersionPeopleSeeIsSemantic() {
        #expect(Bundle.main.versionLine.wholeMatch(of: /Version \d+\.\d+\.\d+ \(\d+\)/) != nil)
    }
}
