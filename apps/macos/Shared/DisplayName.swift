import Foundation

/// Human-readable path display only. Keep the original Unicode string for Core lookups.
func archiveDisplayName(_ raw: String) -> String {
    var visible = ""
    for scalar in raw.unicodeScalars {
        switch scalar.value {
        case 0: visible += "\\0"
        case 9: visible += "\\t"
        case 10: visible += "\\n"
        case 13: visible += "\\r"
        case 92: visible += "\\\\"
        default:
            let properties = scalar.properties
            if properties.isDefaultIgnorableCodePoint ||
                [.control, .format, .lineSeparator, .paragraphSeparator, .unassigned, .privateUse].contains(properties.generalCategory) ||
                (properties.generalCategory == .spaceSeparator && scalar.value != 32) {
                visible += "\\u{" + String(scalar.value, radix: 16) + "}"
            } else {
                visible.unicodeScalars.append(scalar)
            }
        }
    }
    return visible
}
