-- DaVinci Resolve: Workspace > Scripts > Utility > "ClipForge Import Latest Edit"
-- Imports the newest timeline (.fcpxml) the editing engine wrote, plus its subtitles (.srt) into the Media Pool.
-- Installed by scripts\install_resolve_script.ps1. Works in the free version (runs inside Resolve).

local OUTPUT = [[__CLIPFORGE_OUTPUT__]]

local resolve = Resolve()
local project = resolve:GetProjectManager():GetCurrentProject()
if not project then
    print("ClipForge: open or create a project in Resolve first.")
    return
end

-- newest .fcpxml across all output subfolders (dir /s /o-d only sorts inside each folder)
local p = io.popen('powershell -NoProfile -Command "(Get-ChildItem -LiteralPath \'' .. OUTPUT ..
    '\' -Recurse -Filter *.fcpxml | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName"')
local newest = p and p:read("*l")
if p then p:close() end
if not newest or newest == "" then
    print("ClipForge: no .fcpxml found in " .. OUTPUT .. ". Edit a video first (Edit My Video.bat).")
    return
end

local mediaPool = project:GetMediaPool()
local timeline = mediaPool:ImportTimelineFromFile(newest, { importSourceClips = true })
if not timeline then
    print("ClipForge: Resolve could not import " .. newest)
    return
end
project:SetCurrentTimeline(timeline)
print("ClipForge: imported timeline " .. timeline:GetName() .. " from " .. newest)

local srt = newest:gsub("%.fcpxml$", ".srt")
local f = io.open(srt, "r")
if f then
    f:close()
    mediaPool:ImportMedia({ srt })
    print("ClipForge: subtitles added to the Media Pool: " .. srt .. "  (drag it onto the timeline)")
end
