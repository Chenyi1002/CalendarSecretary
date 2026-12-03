import Foundation
import AVFoundation
import Speech

// 按住说话：用 Apple Speech 做端上中文识别，输出 {"text": "..."} JSON。
// 由 secretary.py 通过 `open` 启动，因此必须把结果写到 --out 指定的文件。

var outPath: String?
var localeID = "zh-CN"
var maxSeconds: Double = 15
var silenceSeconds: Double = 1.6
var stopFile: String? = nil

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

func option(_ args: [String], _ name: String) -> String? {
    guard let index = args.firstIndex(of: name), index + 1 < args.count else { return nil }
    return args[index + 1]
}

let args = Array(CommandLine.arguments.dropFirst())
outPath = option(args, "--out")
if let value = option(args, "--locale") { localeID = value }
if let value = option(args, "--max"), let number = Double(value) { maxSeconds = number }
if let value = option(args, "--silence"), let number = Double(value) { silenceSeconds = number }

// 按住说话模式：一直录音，直到 stop 文件出现（前端松开空格时创建）。
stopFile = option(args, "--stop-file")
let holdMode = stopFile != nil
if holdMode && option(args, "--max") == nil { maxSeconds = 30 }

// ------------------------------------------------------------------ 权限

let speechSemaphore = DispatchSemaphore(value: 0)
var speechGranted = false
SFSpeechRecognizer.requestAuthorization { status in
    speechGranted = (status == .authorized)
    speechSemaphore.signal()
}
if speechSemaphore.wait(timeout: .now() + 120) == .timedOut {
    die("SPEECH_PERMISSION_TIMEOUT: 请在系统设置中允许 Listen 使用语音识别")
}
if !speechGranted {
    die("SPEECH_PERMISSION_DENIED: 请在 系统设置 > 隐私与安全性 > 语音识别 中允许 Listen")
}

let micSemaphore = DispatchSemaphore(value: 0)
var micGranted = false
AVCaptureDevice.requestAccess(for: .audio) { granted in
    micGranted = granted
    micSemaphore.signal()
}
if micSemaphore.wait(timeout: .now() + 120) == .timedOut {
    die("MIC_PERMISSION_TIMEOUT: 请在系统设置中允许 Listen 使用麦克风")
}
if !micGranted {
    die("MIC_PERMISSION_DENIED: 请在 系统设置 > 隐私与安全性 > 麦克风 中允许 Listen")
}

// ------------------------------------------------------------- 识别引擎

guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: localeID)) else {
    die("LOCALE_NOT_SUPPORTED: \(localeID)")
}
guard recognizer.isAvailable else {
    die("SPEECH_RECOGNIZER_UNAVAILABLE: 语音识别服务当前不可用")
}

let onDevice = recognizer.supportsOnDeviceRecognition
let request = SFSpeechAudioBufferRecognitionRequest()
request.shouldReportPartialResults = true
request.requiresOnDeviceRecognition = onDevice
request.taskHint = .dictation

let engine = AVAudioEngine()
let input = engine.inputNode
let format = input.outputFormat(forBus: 0)
guard format.sampleRate > 0, format.channelCount > 0 else {
    die("NO_AUDIO_INPUT: 没有可用的麦克风输入")
}
input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
    request.append(buffer)
}

var transcript = ""
var lastChange = Date()
let startedAt = Date()
var finished = false
let finishedLock = NSLock()
var stopping = false
var stopDeadline: Date?
var stopReason = ""
var tapInstalled = true

func stopAudio() {
    if engine.isRunning { engine.stop() }
    if tapInstalled {
        input.removeTap(onBus: 0)
        tapInstalled = false
    }
    request.endAudio()
}

// 松开空格后立刻停录，但给识别器一点时间吐出最终结果。
func endCapture(_ reason: String) {
    if stopping { return }
    stopping = true
    stopReason = reason
    stopDeadline = Date().addingTimeInterval(1.6)
    stopAudio()
}

func finish(_ reason: String) {
    finishedLock.lock()
    if finished {
        finishedLock.unlock()
        return
    }
    finished = true
    finishedLock.unlock()

    stopAudio()

    let trimmed = transcript.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.isEmpty {
        writeOut("{\"error\": \"NO_SPEECH: 没有听到内容（\(reason)）\"}")
        exit(2)
    }
    let payload: [String: Any] = [
        "text": trimmed,
        "locale": localeID,
        "onDevice": onDevice,
        "seconds": Int(Date().timeIntervalSince(startedAt).rounded())
    ]
    let data = try! JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys, .withoutEscapingSlashes])
    writeOut(String(data: data, encoding: .utf8)!)
    exit(0)
}

let task = recognizer.recognitionTask(with: request) { result, error in
    if let result = result {
        transcript = result.bestTranscription.formattedString
        lastChange = Date()
        if result.isFinal {
            finish("识别完成")
        }
    }
    if error != nil {
        if stopping {
            finish(stopReason.isEmpty ? "按住说话结束" : stopReason)
        } else if transcript.isEmpty {
            finish("识别出错")
        }
    }
}

do {
    engine.prepare()
    try engine.start()
} catch {
    die("AUDIO_ENGINE_FAILED: \(error.localizedDescription)")
}

// 轮询：按住说话模式等 stop 文件；普通模式按停顿自动收尾。
let timer = Timer(timeInterval: 0.15, repeats: true) { _ in
    let now = Date()
    if let deadline = stopDeadline {
        if now >= deadline {
            finish(stopReason.isEmpty ? "按住说话结束" : stopReason)
        }
        return
    }
    if holdMode {
        if let path = stopFile, FileManager.default.fileExists(atPath: path) {
            endCapture("按住说话结束")
        } else if now.timeIntervalSince(startedAt) > maxSeconds {
            endCapture("达到最长录音时间")
        }
        return
    }
    if now.timeIntervalSince(startedAt) > maxSeconds {
        if transcript.isEmpty {
            finish("超时且没有说话")
        }
        finish("达到最长录音时间")
    }
    if !transcript.isEmpty && now.timeIntervalSince(lastChange) > silenceSeconds {
        finish("检测到停顿")
    }
}
RunLoop.main.add(timer, forMode: .common)
RunLoop.main.run()