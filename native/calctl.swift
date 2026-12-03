import Foundation
import EventKit
import AppKit

// Minimal EventKit CLI: list calendars, list/create/delete events.
// All dates are interpreted in the machine's current time zone.

let store = EKEventStore()

// Optional file output so the app can be launched via `open` (GUI session,
// where TCC prompts can be shown) and still hand results back to a shell.
var outPath: String? = nil

func writeOut(_ text: String) {
    if let path = outPath {
        try? text.write(toFile: path, atomically: true, encoding: .utf8)
    } else {
        print(text)
    }
}

func die(_ message: String) -> Never {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
    writeOut("{\"error\": \"\(message.replacingOccurrences(of: "\"", with: "\\\""))\"}")
    exit(1)
}

func emit(_ object: Any) {
    let data = try! JSONSerialization.data(
        withJSONObject: object,
        options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    )
    writeOut(String(data: data, encoding: .utf8)!)
}

func requestAccess() {
    let semaphore = DispatchSemaphore(value: 0)
    var granted = false
    var errorText: String?
    if #available(macOS 14.0, *) {
        store.requestFullAccessToEvents { ok, error in
            granted = ok
            errorText = error?.localizedDescription
            semaphore.signal()
        }
    } else {
        store.requestAccess(to: .event) { ok, error in
            granted = ok
            errorText = error?.localizedDescription
            semaphore.signal()
        }
    }
    _ = semaphore.wait(timeout: .now() + 180)
    if !granted {
        die("CALENDAR_PERMISSION_DENIED: \(errorText ?? "not granted")")
    }
}

func sourceTypeName(_ type: EKSourceType) -> String {
    switch type {
    case .local: return "local"
    case .exchange: return "exchange"
    case .calDAV: return "caldav"
    case .mobileMe: return "mobileme"
    case .subscribed: return "subscribed"
    case .birthdays: return "birthdays"
    @unknown default: return "unknown"
    }
}

func formatDate(_ date: Date) -> String {
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = .current
    formatter.dateFormat = "yyyy-MM-dd HH:mm:ss"
    return formatter.string(from: date)
}

func parseDate(_ text: String) -> Date? {
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = .current
    for format in ["yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd HH:mm", "yyyy-MM-dd"] {
        formatter.dateFormat = format
        if let date = formatter.date(from: text) { return date }
    }
    let iso = ISO8601DateFormatter()
    iso.timeZone = .current
    if let date = iso.date(from: text) { return date }
    let fractional = ISO8601DateFormatter()
    fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return fractional.date(from: text)
}

func hexColor(_ color: NSColor?) -> String {
    guard let color = color, let srgb = color.usingColorSpace(.sRGB) else {
        return "#0A84FF"
    }
    return String(format: "#%02X%02X%02X",
                  Int(round(srgb.redComponent * 255)),
                  Int(round(srgb.greenComponent * 255)),
                  Int(round(srgb.blueComponent * 255)))
}

func eventJSON(_ event: EKEvent) -> [String: Any] {
    let calendar = event.calendar
    let calendarTitle: String = calendar?.title ?? ""
    let color: NSColor? = calendar?.color
    let writable: Bool = calendar?.allowsContentModifications ?? false
    let sourceTitle: String = calendar?.source.title ?? ""
    var payload: [String: Any] = [
        "id": event.eventIdentifier ?? "",
        "title": event.title ?? "",
        "start": formatDate(event.startDate),
        "end": formatDate(event.endDate),
        "allDay": event.isAllDay,
        "calendar": calendarTitle,
        "calendarColor": hexColor(color),
        "writable": writable,
        "source": sourceTitle,
        "notes": event.notes ?? "",
        "location": event.location ?? "",
        "alarms": event.alarms?.map { Int(round(-$0.relativeOffset / 60.0)) } ?? []
    ]
    if let url = event.url?.absoluteString { payload["url"] = url }
    return payload
}

func writableCalendars() -> [EKCalendar] {
    store.calendars(for: .event).filter { $0.allowsContentModifications }
}

func pickCalendar(name: String?) -> EKCalendar? {
    let calendars = writableCalendars()
    if let name = name, !name.isEmpty {
        if let match = calendars.first(where: { $0.title == name }) { return match }
        die("CALENDAR_NOT_FOUND: \(name)")
    }
    if let preferred = calendars.first(where: {
        $0.source.sourceType == .calDAV && $0.source.title.lowercased().contains("icloud")
    }) {
        return preferred
    }
    return store.defaultCalendarForNewEvents ?? calendars.first
}

func option(_ args: [String], _ name: String) -> String? {
    guard let index = args.firstIndex(of: name), index + 1 < args.count else { return nil }
    return args[index + 1]
}

func flag(_ args: [String], _ name: String) -> Bool {
    args.contains(name)
}

let args = Array(CommandLine.arguments.dropFirst())
if let path = option(args, "--out") { outPath = path }
guard let command = args.first else {
    die("usage: calctl <calendars|list|create|delete> [options]")
}

requestAccess()

switch command {
case "calendars":
    let items: [[String: Any]] = store.calendars(for: .event).map { calendar in
        [
            "title": calendar.title,
            "id": calendar.calendarIdentifier,
            "source": calendar.source.title,
            "sourceType": sourceTypeName(calendar.source.sourceType),
            "writable": calendar.allowsContentModifications,
            "isDefault": store.defaultCalendarForNewEvents?.calendarIdentifier == calendar.calendarIdentifier
        ]
    }
    emit(items)

case "list":
    guard let startText = option(args, "--start"), let endText = option(args, "--end"),
          let start = parseDate(startText), let end = parseDate(endText) else {
        die("LIST_REQUIRES --start and --end (yyyy-MM-dd HH:mm:ss)")
    }
    let calendars: [EKCalendar]?
    if let name = option(args, "--calendar"), !name.isEmpty {
        calendars = writableCalendars().filter { $0.title == name }
    } else {
        calendars = nil
    }
    let predicate = store.predicateForEvents(withStart: start, end: end, calendars: calendars)
    let events = store.events(matching: predicate)
        .sorted { $0.startDate < $1.startDate }
        .map(eventJSON)
    emit(events)

case "create":
    guard let title = option(args, "--title"), !title.isEmpty,
          let startText = option(args, "--start"), let endText = option(args, "--end"),
          let start = parseDate(startText), let end = parseDate(endText) else {
        die("CREATE_REQUIRES --title, --start, --end")
    }
    guard end > start else { die("END_MUST_BE_AFTER_START") }
    guard let calendar = pickCalendar(name: option(args, "--calendar")) else {
        die("NO_WRITABLE_CALENDAR")
    }
    let event = EKEvent(eventStore: store)
    event.calendar = calendar
    event.title = title
    event.startDate = start
    event.endDate = end
    event.isAllDay = flag(args, "--all-day")
    if let notes = option(args, "--notes") { event.notes = notes }
    if let location = option(args, "--location") { event.location = location }
    if let alarmText = option(args, "--alarm"), let minutes = Int(alarmText), minutes >= 0 {
        event.addAlarm(EKAlarm(relativeOffset: -Double(minutes) * 60.0))
    }
    do {
        try store.save(event, span: .thisEvent, commit: true)
    } catch {
        die("SAVE_FAILED: \(error.localizedDescription)")
    }
    emit(eventJSON(event))

case "delete":
    guard let identifier = option(args, "--id"), !identifier.isEmpty else {
        die("DELETE_REQUIRES --id")
    }
    guard let event = store.event(withIdentifier: identifier) else {
        die("EVENT_NOT_FOUND: \(identifier)")
    }
    do {
        try store.remove(event, span: .thisEvent, commit: true)
    } catch {
        die("DELETE_FAILED: \(error.localizedDescription)")
    }
    emit(["deleted": identifier])

case "make-calendar":
    guard let name = option(args, "--name"), !name.isEmpty else {
        die("MAKE_CALENDAR_REQUIRES --name")
    }
    if let existing = store.calendars(for: .event).first(where: { $0.title == name }) {
        emit(["created": false, "title": existing.title,
              "id": existing.calendarIdentifier, "source": existing.source.title])
        break
    }
    guard let source = store.sources.first(where: {
        $0.sourceType == .calDAV && $0.title.lowercased().contains("icloud")
    }) else {
        die("NO_ICLOUD_SOURCE")
    }
    let calendar = EKCalendar(for: .event, eventStore: store)
    calendar.title = name
    calendar.source = source
    do {
        try store.saveCalendar(calendar, commit: true)
    } catch {
        die("SAVE_CALENDAR_FAILED: \(error.localizedDescription)")
    }
    emit(["created": true, "title": calendar.title,
          "id": calendar.calendarIdentifier, "source": calendar.source.title])

default:
    die("UNKNOWN_COMMAND: \(command)")
}