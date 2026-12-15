-- TrueCadence for DaVinci Resolve (Workspace > Scripts > TrueCadence).
-- Asks for the TrueCadence settings and sends the selected timeline clips (or the clip under the playhead), or the
-- selected media pool clips, to TrueCadence with a progress bar. Timeline clips get the fixed clip as a new take on
-- the same timeline clip, in sync; media pool clips get the fixed clip imported into the current bin.
-- Installed by TrueCadence ("Install DaVinci Resolve Script" in the macOS app, or the button / `--install-resolve`
-- in the open-source version); the lines below are filled in then. Works with either:
--   mac  = the TrueCadence macOS app: every option of the app
--   open = the open-source TrueCadence (macOS, Windows, Linux): the options that version has

local CLI = "__TRUECADENCE_CLI__"        -- program that must exist
local ENGINE = "__TRUECADENCE_ENGINE__"  -- "mac" or "open" (left unfilled by the macOS app: mac)
local CMD = "__TRUECADENCE_CMD__"        -- open: command that runs TrueCadence's command line
if ENGINE:sub(1, 2) == "__" then ENGINE = "mac" end
local MAC = ENGINE == "mac"

local WIN = package.config:sub(1, 1) == "\\"
local SEP = WIN and "\\" or "/"
local HOME = os.getenv(WIN and "USERPROFILE" or "HOME") or ""
local FALLBACK_DIR = HOME .. SEP .. (WIN and "Videos" or "Movies") .. SEP .. "TrueCadence"  -- source folder read-only
local TMP = WIN and (os.getenv("TEMP") or HOME) or (os.getenv("TMPDIR") or "/tmp"):gsub("/$", "")

local function q(s)
    if WIN then return '"' .. tostring(s) .. '"' end
    return "'" .. tostring(s):gsub("'", "'\\''") .. "'"
end
local function exists(path) local h = io.open(path, "r"); if h then h:close() end; return h ~= nil end
local function writable(dir)
    local probe = dir .. SEP .. ".truecadence_write_test"
    local h = io.open(probe, "w"); if not h then return false end
    h:close(); os.remove(probe); return true
end
math.randomseed(os.time())
local function tmpfile(ext) return string.format("%s%struecadence_%d_%06d%s", TMP, SEP, os.time(), math.random(0, 999999), ext) end
local function fail(msg) print("TrueCadence: " .. msg); error(msg, 0) end

local resolve = Resolve and Resolve() or bmd.scriptapp("Resolve")
local project = resolve:GetProjectManager():GetCurrentProject()
if not project then fail("open a project first") end
local timeline = project:GetCurrentTimeline()
if not exists(CLI) then fail("TrueCadence not found at " .. CLI .. ". Install the script again from TrueCadence.") end
local RUN = MAC and string.format("TRUECADENCE_TOOLS=%s %s", q((CLI:gsub("/MacOS/[^/]*$", "/Resources/tools"))), q(CLI)) or CMD

local pool = project:GetMediaPool()
local tlFps = tonumber((timeline or project):GetSetting("timelineFrameRate"))

-- What can be processed. Jobs: { it = timeline item } or { mpi = media pool clip }.
local SOURCES = {}
local function add(label, jobs) if #jobs > 0 then SOURCES[#SOURCES + 1] = { string.format(label, #jobs), jobs } end end
if timeline then
    local sel = {}
    for _, it in ipairs(timeline:GetSelectedClips() or {}) do
        if it:GetTrackTypeAndIndex()[1] == "video" and it:GetMediaPoolItem() then sel[#sel + 1] = { it = it } end
    end
    add("Selected timeline clips (%d)", sel)
end
local poolSel = {}
for _, mpi in ipairs(pool:GetSelectedClips() or {}) do
    if (mpi:GetClipProperty("Type") or ""):find("Video") and (mpi:GetClipProperty("File Path") or "") ~= "" then
        poolSel[#poolSel + 1] = { mpi = mpi }
    end
end
add("Selected media pool clips (%d)", poolSel)
if timeline and not (SOURCES[1] and SOURCES[1][2][1].it) then
    local it = timeline:GetCurrentVideoItem()
    if it and it:GetMediaPoolItem() then add("Clip under the playhead (%d)", { { it = it } }) end
end
if #SOURCES == 0 then fail("select clips on the timeline or in the media pool, or park the playhead on a clip") end

-- Settings, the same choices as the TrueCadence window. Each entry: { label, value [, file extension] }.
local FPS = { { "Timeline (" .. tlFps .. ")", tlFps }, { "Same as source", "same" } }
for _, f in ipairs({ 24, 25, 30, 48, 50, 60 }) do FPS[#FPS + 1] = { f .. " fps", f } end
FPS[#FPS + 1] = { "Custom…", "custom" }
local SPEED = { { "Normal", 1 }, { "½ slow-mo", 2 }, { "¼ slow-mo", 4 } }
if MAC then SPEED[#SPEED + 1] = { "Slight speed-up (24 → 25, no new frames)", "conform" } end
local UPSCALE = { { "None", 1 }, { "2×", 2 }, { "4×", 4 } }
local UPSCALER = { { "SPAN", "span" }, { "Nomos2", "nomos" } }
if MAC then UPSCALER[#UPSCALER + 1] = { "Apple (macOS 26+, clips up to 1920×1080)", "apple" } end
local CODEC = { { "ProRes 422 HQ · 10-bit (for editing)", "prores", "mov" } }
if MAC then CODEC[#CODEC + 1] = { "ProRes 4444 XQ · 10-bit + alpha", "prores4444", "mov" } end
CODEC[#CODEC + 1] = { "HEVC · keeps 10-bit", "hevc", "mp4" }
CODEC[#CODEC + 1] = { "H.264 · 8-bit (plays everywhere)", "h264", "mp4" }
local SENS = { { "0.5×", 0.5 }, { "0.75×", 0.75 }, { "Default", 1 }, { "1.25×", 1.25 }, { "1.5×", 1.5 }, { "1.75×", 1.75 }, { "2×", 2 }, { "3×", 3 }, { "4×", 4 } }
local LISTS = { src = SOURCES, fps = FPS, speed = SPEED, upscale = UPSCALE, upscaler = UPSCALER, codec = CODEC, sens = SENS }
local CHECKS = { { "risky", "Play safe on risky frames", "--safe-risky" } }
if MAC then
    LISTS.blur = { { "Off", 0 }, { "45°", 45 }, { "90°", 90 }, { "180°", 180 }, { "270°", 270 }, { "360°", 360 } }
    LISTS.calm = { { "Off", 0 }, { "Light", 1 }, { "Strong", 2 } }
    LISTS.grain = { { "Off", 0 }, { "Light", 1 }, { "Medium", 2 }, { "Heavy", 3 } }
    LISTS.gauge = { { "35mm", 35 }, { "16mm", 16 }, { "65/70mm", 65 } }
    -- Match look: any clip being processed (as in the app, the reference itself is left as it is).
    local look, seen = { { "Off", false } }, {}
    for _, s in ipairs(SOURCES) do
        for _, j in ipairs(s[2]) do
            local mpi = j.it and j.it:GetMediaPoolItem() or j.mpi
            local path = mpi:GetClipProperty("File Path")
            if path and path ~= "" and not seen[path] then seen[path] = true; look[#look + 1] = { mpi:GetName(), path } end
        end
    end
    LISTS.look = look
    CHECKS = { { "color", "Smooth colour jumps", "--color-match" }, { "steady", "Steady camera wobble", "--steady" },
               { "risky", "Play safe on risky frames", "--safe-risky" }, { "deband", "Remove banding", "--deband" },
               { "trim", "Trim still start and end", "--trim-still" }, { "loop", "Seamless loop", "--loop" } }
end

local ui = resolve:Fusion().UIManager
local disp = bmd.UIDispatcher(ui)
local function row(label, ...)
    local g = { ui:Label{ Text = label, MinimumSize = { 170, 0 }, Weight = 0 } }
    for _, x in ipairs({ ... }) do g[#g + 1] = x end
    return ui:HGroup(g)
end
local function combo(id) return ui:ComboBox{ ID = id } end
local rows = {
    row("Process", combo("src")),
    row("Frame rate", combo("fps"), ui:LineEdit{ ID = "custom", Text = "120", PlaceholderText = "1–240 fps", Enabled = false }),
    row("Speed", combo("speed")),
    row("AI upscale", combo("upscale"), combo("upscaler")),
    row("Format", combo("codec")),
    row("Sensitivity", combo("sens")),
}
if MAC then
    rows[#rows + 1] = ui:Label{ Text = "Advanced (off by default; turn on only what a clip needs)", Weight = 0 }
    rows[#rows + 1] = row("Motion blur", combo("blur"))
    rows[#rows + 1] = row("Calm boiling textures", combo("calm"))
    rows[#rows + 1] = row("Film grain", combo("grain"), combo("gauge"))
    rows[#rows + 1] = row("Match look to", combo("look"))
end
for i = 1, #CHECKS, 2 do
    local pair = { ui:CheckBox{ ID = CHECKS[i][1], Text = CHECKS[i][2] } }
    if CHECKS[i + 1] then pair[2] = ui:CheckBox{ ID = CHECKS[i + 1][1], Text = CHECKS[i + 1][2] } end
    rows[#rows + 1] = ui:HGroup(pair)
end
rows[#rows + 1] = ui:Label{ ID = "status", Text = "Saved next to the original. Timeline clips get it as a new take.", WordWrap = true, Weight = 0 }
rows[#rows + 1] = ui:Slider{ ID = "bar", Minimum = 0, Maximum = 1000, Value = 0, Enabled = false, Weight = 0 }  -- progress bar
rows[#rows + 1] = ui:HGroup{ ui:HGap(0, 1), ui:Button{ ID = "cancel", Text = "Cancel" }, ui:Button{ ID = "go", Text = "Render", Default = true } }
local win = disp:AddWindow({ ID = "SF", WindowTitle = "TrueCadence", Geometry = { 400, 200, 560, MAC and 640 or 430 } }, ui:VGroup(rows))
local w = win:GetItems()
for id, list in pairs(LISTS) do for _, e in ipairs(list) do w[id]:AddItem(e[1]) end end
w.sens.CurrentIndex = 2
-- The last settings used come back next time (a small text file in the user's home folder).
local PREFS = (os.getenv("APPDATA") or os.getenv("HOME") or ".") .. (os.getenv("APPDATA") and "\\TrueCadence-resolve.txt" or "/.truecadence-resolve")
local function remembered()
    local ids = {}
    for id in pairs(LISTS) do if id ~= "look" then ids[#ids + 1] = id end end
    return ids
end
do
    local h = io.open(PREFS, "r")
    if h then
        for line in h:lines() do
            local k, v = line:match("^(%w+)=(.*)$")
            if k == "custom" then w.custom.Text = v
            elseif k and LISTS[k] and k ~= "look" and tonumber(v) and LISTS[k][tonumber(v) + 1] then w[k].CurrentIndex = tonumber(v)
            elseif k then for _, c in ipairs(CHECKS) do if c[1] == k then w[k].Checked = v == "1" end end end
        end
        h:close()
    end
end
local function remember()
    local h = io.open(PREFS, "w")
    if not h then return end
    for _, id in ipairs(remembered()) do h:write(id, "=", w[id].CurrentIndex, "\n") end
    h:write("custom=", w.custom.Text, "\n")
    for _, c in ipairs(CHECKS) do h:write(c[1], "=", w[c[1]].Checked and "1" or "0", "\n") end
    h:close()
end
local function sync()
    w.custom.Enabled = FPS[w.fps.CurrentIndex + 1][2] == "custom"
    w.upscaler.Enabled = w.upscale.CurrentIndex > 0
    if MAC then w.gauge.Enabled = w.grain.CurrentIndex > 0 end
end
function win.On.fps.CurrentIndexChanged() sync() end
function win.On.upscale.CurrentIndexChanged() sync() end
if MAC then function win.On.grain.CurrentIndexChanged() sync() end end
sync()
local timer = ui:Timer{ ID = "tick", Interval = 250 }

local opts, flags, job, total, skipped = nil, nil, nil, 0, {}  -- job: the clip rendering now
local queue, done, binned, state = {}, 0, 0, "settings"          -- settings -> running -> finished

local function setStatus(text, frac)
    w.status.Text = text
    if frac then w.bar.Value = math.floor(frac * 1000) end
end

-- Starts TrueCadence in the background for one job; returns the job, or nil if it is skipped.
local function start(j)
    local mpi = j.it and j.it:GetMediaPoolItem() or j.mpi
    local name = j.it and j.it:GetName() or mpi:GetName()
    local src = mpi:GetClipProperty("File Path")
    local why = (src == nil or src == "") and "no media file"
        -- Timeline only: its selected take is already the fixed clip. A media pool clip was picked on purpose.
        or (j.it and (src:find("_truecadence", 1, true) or src:find("_steadyframe", 1, true)) and "already fixed; pick the original take to redo it")
    if why then skipped[#skipped + 1] = name .. " (" .. why .. ")"; print("TrueCadence: skipped " .. skipped[#skipped]); return nil end
    local outFps = opts.fps == "same" and (tonumber(mpi:GetClipProperty("FPS")) or tlFps) or opts.fps
    -- Next to the original: clip.mp4 -> clip_truecadence_50fps.mov (never overwrites: _2, _3 ...).
    local dir, base = src:match("^(.*)[/\\]([^/\\]+)$")
    base = base:gsub("%.[^.]*$", ""):gsub("_truecadence_.*$", ""):gsub("_steadyframe_.*$", "") .. "_truecadence_" .. tostring(outFps):gsub("%.", "_") .. "fps"
        .. (opts.slow > 1 and ("_slow" .. opts.slow .. "x") or "")
    if not writable(dir) then
        dir = FALLBACK_DIR
        os.execute(WIN and ("mkdir " .. q(dir) .. " 2>nul") or ("mkdir -p " .. q(dir)))
    end
    local out, n = string.format("%s%s%s.%s", dir, SEP, base, opts.codec[3]), 2
    while exists(out) do out = string.format("%s%s%s_%d.%s", dir, SEP, base, n, opts.codec[3]); n = n + 1 end
    local log, markers = tmpfile(".log"), tmpfile(".json")
    print("TrueCadence: fixing " .. src .. " -> " .. out)
    local cmd = string.format("%s %s --fps %s %s --markers %s -o %s", RUN, q(src), tostring(outFps), flags, q(markers), q(out))
    local pid
    -- The open-source engine writes its own log (a window app has no console output) and its PID, for Cancel.
    local sink = q(log)
    if not MAC then cmd = cmd .. " --log " .. q(log); sink = WIN and "nul" or "/dev/null" end
    if WIN then
        local bat = tmpfile(".bat")  -- a batch file keeps the quoting simple
        local h = io.open(bat, "w")
        h:write("@echo off\r\n", cmd, " > ", sink, " 2>&1\r\n", "echo EXIT:%errorlevel%>> ", q(log), "\r\n"); h:close()
        os.execute('start "" /b ' .. q(bat))
        j.bat = bat
    else
        local p = io.popen(string.format("( %s > %s 2>&1; echo EXIT:$? >> %s ) & echo $!", cmd, sink, q(log)))
        pid = p:read("*l"); p:close()
    end
    return { it = j.it, out = out, log = log, markers = markers, pid = pid, bat = j.bat, outFps = outFps, name = name }
end

-- The command line's output (it rewrites its progress line with \r).
local function tail(path)
    local h = io.open(path, "r"); if not h then return "" end
    local size = h:seek("end"); h:seek("set", math.max(0, size - 4000))
    local text = h:read("*a"); h:close()
    return text
end
local function lastLine(text)
    local last = ""
    for line in text:gmatch("[^\r\n]+") do if line:find("%S") and not line:find("^EXIT:") then last = line end end
    return last
end

-- TrueCadence's review markers ({"markers": [{"frame", "duration", "kind", "note"}]}, frames of the fixed file)
-- go on the imported clip, so they show on its timeline take too.
local MARKER_COLOR = { repaired = "Green", cut = "Blue", risky = "Red", seam = "Cyan", text = "Yellow" }
local function addMarkers(clip, path)
    local h = io.open(path, "r"); if not h then return 0 end
    local text = h:read("*a"); h:close(); os.remove(path)
    local n = 0
    for m in (text:match('"markers"%s*:%s*(%b[])') or ""):gmatch("%b{}") do
        local frame, kind = tonumber(m:match('"frame"%s*:%s*(%d+)')), m:match('"kind"%s*:%s*"(%a+)"')
        -- Hide escaped backslashes and quotes while finding the note's closing quote, then unescape.
        local note = (m:gsub("\\\\", "\1"):gsub('\\"', "\2"):match('"note"%s*:%s*"(.-)"') or "")
            :gsub("\\(.)", "%1"):gsub("\2", '"'):gsub("\1", "\\")
        if frame and clip:AddMarker(frame, MARKER_COLOR[kind] or "Cream", "TrueCadence: " .. (kind or "note"), note,
                                    tonumber(m:match('"duration"%s*:%s*(%d+)')) or 1) then n = n + 1 end
    end
    return n
end

local function cleanup(j) os.remove(j.log); if j.bat then os.remove(j.bat) end end

local function finish(ok)
    local text = tail(job.log); cleanup(job)
    if not ok then
        os.remove(job.markers); print(text)
        skipped[#skipped + 1] = job.name .. " (failed: " .. lastLine(text) .. ")"
        print("TrueCadence: failed on " .. job.name); return
    end
    local clip = pool:ImportMedia({ job.out }); clip = clip and clip[1]
    if not clip then print("TrueCadence: could not import " .. job.out); os.remove(job.markers); return end
    print(string.format("TrueCadence: %d review markers on %s", addMarkers(clip, job.markers), clip:GetName()))
    -- Media pool clip, or a setting that changes the clip's length (no take could stay in sync): into the bin.
    if not job.it or opts.lengthChanges then
        done = done + 1; if job.it then binned = binned + 1 end; return
    end
    -- Fixed clip keeps the source's duration at outFps: map the trimmed range across by time.
    local first = math.floor(job.it:GetSourceStartTime() * job.outFps + 0.5)
    local length = math.floor(job.it:GetDuration() * job.outFps / tlFps + 0.5)
    -- Added as a take on the same timeline clip (Take Selector), so the original stays one click away.
    if job.it:AddTake(clip, first, first + length) and job.it:SelectTakeByIndex(job.it:GetTakesCount()) then
        done = done + 1
    else
        print("TrueCadence: could not add take " .. job.out)
    end
end

local function stopAll(msg)
    timer:Stop()
    state = "finished"
    setStatus(msg)
    w.cancel.Text = "Close"; w.go.Enabled = false
    print("TrueCadence: " .. msg)
end

function disp.On.Timeout()
    if state ~= "running" then return end
    if job then
        local text = tail(job.log)
        local code = text:match("EXIT:(%d+)")
        if code then
            finish(code == "0"); job = nil
        else
            job.pid = job.pid or text:match("PID:(%d+)")
            local last = lastLine(text)
            local idx = total - #queue
            local pct = last:match("analyzing (%d+)%%")
            local rpct = last:match("rendering (%d+)%%")
            local a, b = last:match("Frame (%d+) of (%d+)")
            if pct then setStatus(string.format("Clip %d of %d · analysing %s%%", idx, total, pct), tonumber(pct) / 100)
            elseif rpct then setStatus(string.format("Clip %d of %d · rendering %s%%", idx, total, rpct), tonumber(rpct) / 100)
            elseif a then setStatus(string.format("Clip %d of %d · frame %s of %s", idx, total, a, b), tonumber(a) / tonumber(b))
            else setStatus(string.format("Clip %d of %d · starting…", idx, total), 0) end
            return
        end
    end
    while not job and #queue > 0 do job = start(table.remove(queue, 1)) end
    if not job then
        w.bar.Value = 1000
        stopAll(string.format("Done: %d of %d clips fixed.", done, total)
            .. (binned > 0 and string.format("\n%d timeline clip(s) went to the bin, not as a take: the chosen speed / loop / trim changes their length.", binned) or "")
            .. (#skipped > 0 and "\nSkipped: " .. table.concat(skipped, ", ") or ""))
    end
end

function win.On.go.Clicked()
    if state ~= "settings" then return end
    remember()
    local function pick(id) return LISTS[id][w[id].CurrentIndex + 1] end
    local fps = pick("fps")[2]
    if fps == "custom" then
        fps = tonumber((w.custom.Text:gsub(",", ".")))
        if not fps or fps < 1 or fps > 240 then setStatus("Custom frame rate must be between 1 and 240."); return end
    end
    local speed = pick("speed")[2]
    opts = { fps = fps, codec = pick("codec"), slow = type(speed) == "number" and speed or 1 }
    local f = { "--codec " .. opts.codec[2], "--upscale " .. pick("upscale")[2], "--sensitivity " .. pick("sens")[2] }
    if pick("upscale")[2] > 1 then f[#f + 1] = "--upscaler " .. pick("upscaler")[2] end
    if opts.slow > 1 then f[#f + 1] = "--slow " .. opts.slow end
    if speed == "conform" then f[#f + 1] = "--conform" end
    opts.lengthChanges = opts.slow > 1 or speed == "conform"
    if MAC then
        if pick("blur")[2] > 0 then f[#f + 1] = "--shutter " .. pick("blur")[2] end
        if pick("calm")[2] > 0 then f[#f + 1] = "--deflicker " .. pick("calm")[2] end
        if pick("grain")[2] > 0 then f[#f + 1] = "--grain " .. pick("grain")[2] .. " --gauge " .. pick("gauge")[2] end
        if pick("look")[2] then f[#f + 1] = "--match-look " .. q(pick("look")[2]) end
        opts.lengthChanges = opts.lengthChanges or w.loop.Checked or w.trim.Checked
    else
        f[#f + 1] = "--progress"
    end
    for _, c in ipairs(CHECKS) do if w[c[1]].Checked then f[#f + 1] = c[3] end end
    flags = table.concat(f, " ")
    for id in pairs(LISTS) do w[id].Enabled = false end
    for _, c in ipairs(CHECKS) do w[c[1]].Enabled = false end
    w.custom.Enabled = false; w.go.Enabled = false
    for i, j in ipairs(pick("src")[2]) do queue[i] = j end
    total = #queue
    state = "running"
    setStatus("Starting…", 0)
    timer:Start()
end

local function cancel()
    if state == "running" then
        if job then
            -- Stop TrueCadence and its ffmpeg children; drop the half-written file.
            if WIN then
                if job.pid then os.execute("taskkill /F /T /PID " .. job.pid .. " >nul 2>&1") end
            elseif job.pid then
                os.execute(string.format("for p in $(pgrep -P %s); do pkill -P $p; kill $p; done; kill %s", job.pid, job.pid))
            end
            cleanup(job); os.remove(job.markers); os.remove(job.out); job = nil
        end
        queue = {}
        stopAll(string.format("Cancelled: %d of %d clips fixed.", done, total))
    else
        disp:ExitLoop()
    end
end
function win.On.cancel.Clicked() cancel() end
function win.On.SF.Close() if state == "running" then cancel() end; disp:ExitLoop() end

win:Show(); disp:RunLoop(); win:Hide()
