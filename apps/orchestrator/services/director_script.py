"""Self-hosted CSP online Lua Auto-Director camera script for the Ghost Spectator client.

Zero-impact on regular driver rigs: immediately returns when the local driver name
is not "Spectator". On the Monitor 2 Spectator client, automatically tracks human
drivers only (ignoring AI/traffic bots), cycles camera angles, and renders a clean
broadcast lower-third overlay.
"""

from __future__ import annotations

VALID_DIRECTOR_MODES: tuple[str, ...] = ("auto", "leader", "action", "manual")
VALID_CAMERA_MODES: tuple[str, ...] = ("mix", "tv", "chase", "onboard")

_DIRECTOR_LUA_TEMPLATE = r"""-- CorsaConnect Smart Auto-Director (CSP Online Server Script)
-- Active ONLY when local driver name is "Spectator". Zero effect on player rigs.

local DIRECTOR_MODE = "__DIRECTOR_MODE__"
local CAMERA_MODE = "__CAMERA_MODE__"
local SWITCH_INTERVAL = __SWITCH_INTERVAL__
local POSITION_REPORT_URL = "__POSITION_REPORT_URL__"
local CAM_SWITCH_INTERVAL = 18.0
local LEADER_MIN_HOLD = 10.0

local elapsed = 0.0
local switchTimer = 0.0
local camTimer = 0.0
local posReportTimer = 0.0
local focusedIdx = -1
local cycleCursor = 0
local camStep = 1
local activeCameraLabel = "TV CAM"
local lastErrorLogged = false
local selfIsSpectator = nil
local peerScores = {}

local function isSpectatorName(name)
    if type(name) ~= "string" then
        return false
    end
    return string.lower(name) == "spectator"
end

local function isAiOrTrafficName(name)
    if type(name) ~= "string" or name == "" then
        return false
    end
    local trimmed = string.match(name, "^%s*(.-)%s*$") or ""
    local lower = string.lower(trimmed)
    if lower == "spectator"
        or lower == "traffic"
        or lower == "ai"
        or string.find(lower, "^traffic[%s_%-%d]")
        or string.find(lower, "^ai[%s_%-%d]")
        or string.find(lower, "^bot[%s_%-%d]")
    then
        return true
    end
    return false
end

local function isAiOrTrafficTeam(carIdx)
    if ac and ac.getDriverTeam then
        local okT, team = pcall(ac.getDriverTeam, carIdx)
        if okT and type(team) == "string" and team ~= "" then
            local tLower = string.lower(string.match(team, "^%s*(.-)%s*$") or "")
            if tLower == "traffic" or tLower == "ai" or tLower == "spectator" then
                return true
            end
        end
    end
    return false
end

local function checkIsSpectator()
    if selfIsSpectator ~= nil then
        return selfIsSpectator
    end
    if not ac or not ac.getDriverName then
        return false
    end
    local okN, resN = pcall(ac.getDriverName, 0)
    if okN and type(resN) == "string" and resN ~= "" then
        selfIsSpectator = isSpectatorName(resN)
        return selfIsSpectator
    end
    return false
end

local function getCarName(idx, carObj)
    if ac and ac.getDriverName then
        local okN, resN = pcall(ac.getDriverName, idx)
        if okN and type(resN) == "string" and resN ~= "" then
            return resN
        end
    end
    if carObj then
        local okD, d = pcall(function() return carObj.driverName end)
        if okD and type(d) == "string" and d ~= "" then
            return d
        end
    end
    return "Driver " .. tostring(idx)
end

local function collectHumanCars(sim)
    local humans = {}
    local count = 1
    local okCnt, c = pcall(function() return sim.carsCount end)
    if okCnt and type(c) == "number" and c > 1 then
        count = c
    end
    for i = 1, count - 1 do
        local okCar, car = pcall(ac.getCar, i)
        if okCar and car ~= nil then
            local okConn, isConn = pcall(function() return car.isConnected end)
            local okAi, isAi = pcall(function() return car.isAIControlled end)
            if okConn and isConn and not (okAi and isAi) then
                local name = getCarName(i, car)
                if not isAiOrTrafficName(name) and not isAiOrTrafficTeam(i) then
                    local okSpd, spd = pcall(function() return car.speedKmh end)
                    local okPit, inPit = pcall(function() return car.isInPit end)
                    local okPos, rpos = pcall(function() return car.racePosition end)
                    table.insert(humans, {
                        index = i,
                        name = name,
                        speed = (okSpd and tonumber(spd)) or 0.0,
                        inPit = (okPit and inPit) or false,
                        racePos = (okPos and tonumber(rpos)) or 0,
                        car = car,
                    })
                end
            end
        end
    end
    return humans
end

local function countNearbyCars(sim, targetCar)
    local okTP, tPos = pcall(function() return targetCar.position end)
    if not okTP or not tPos then
        return 0
    end
    local count = 1
    local okCnt, c = pcall(function() return sim.carsCount end)
    if okCnt and type(c) == "number" then
        count = c
    end
    local nearby = 0
    for i = 1, count - 1 do
        local okO, other = pcall(ac.getCar, i)
        if okO and other and other ~= targetCar then
            local okOP, oPos = pcall(function() return other.position end)
            if okOP and oPos then
                local dx = (oPos.x or 0) - (tPos.x or 0)
                local dy = (oPos.y or 0) - (tPos.y or 0)
                local dz = (oPos.z or 0) - (tPos.z or 0)
                if math.abs(dy) <= 4.0 and (dx * dx + dz * dz) <= 900.0 then
                    nearby = nearby + 1
                end
            end
        end
    end
    return nearby
end

local function applyCameraMode(desiredStyle)
    if not ac or not ac.setCurrentCamera or not ac.CameraMode then
        return
    end
    local modeEnum = nil
    if desiredStyle == "tv" then
        activeCameraLabel = "TV CAM"
        local ok, v = pcall(function() return ac.CameraMode.Track end)
        if ok then modeEnum = v end
    elseif desiredStyle == "chase" then
        activeCameraLabel = "CHASE CAM"
        local ok, v = pcall(function() return ac.CameraMode.Drivable end)
        if ok then modeEnum = v end
    elseif desiredStyle == "onboard" then
        activeCameraLabel = "ONBOARD"
        local ok, v = pcall(function() return ac.CameraMode.OnBoardFree end)
        if ok then modeEnum = v end
    end
    if modeEnum ~= nil then
        pcall(ac.setCurrentCamera, modeEnum)
    end
end

local function stepMixCamera()
    if CAMERA_MODE ~= "mix" then
        applyCameraMode(CAMERA_MODE)
        return
    end
    local seq = { "tv", "chase", "onboard" }
    camStep = (camStep % #seq) + 1
    applyCameraMode(seq[camStep])
end

local function pickNextTarget(sim, humans)
    if #humans == 0 then
        return -1
    end
    local moving = {}
    for _, h in ipairs(humans) do
        if not h.inPit and h.speed > 10.0 then
            table.insert(moving, h)
        end
    end
    local pool = #moving > 0 and moving or humans

    if DIRECTOR_MODE == "leader" then
        local best = pool[1]
        local bestScore = -1
        for _, h in ipairs(pool) do
            local ps = peerScores[h.index] or 0
            if ps > bestScore then
                bestScore = ps
                best = h
            end
        end
        if bestScore <= 0 then
            local bestPos = 999
            for _, h in ipairs(pool) do
                if h.racePos > 0 and h.racePos < bestPos then
                    bestPos = h.racePos
                    best = h
                end
            end
        end
        return best.index
    elseif DIRECTOR_MODE == "action" then
        local best = pool[1]
        local bestWeight = -1
        for _, h in ipairs(pool) do
            local near = countNearbyCars(sim, h.car)
            local weight = h.speed * 0.6 + near * 45.0
            if weight > bestWeight then
                bestWeight = weight
                best = h
            end
        end
        return best.index
    else
        cycleCursor = (cycleCursor % #pool) + 1
        return pool[cycleCursor].index
    end
end

local function focusTargetCar(idx)
    if idx < 1 then
        return
    end
    focusedIdx = idx
    if ac and ac.focusCar then
        pcall(ac.focusCar, idx)
    end
end

local function pushFont(weight)
    if ui and ui.pushDWriteFont then
        local ok = pcall(ui.pushDWriteFont, "Segoe UI:@System;Weight=" .. weight)
        return ok
    end
    return false
end

local function popFont(pushed)
    if pushed and ui and ui.popDWriteFont then
        pcall(ui.popDWriteFont)
    end
end

local function drawTextW(text, fontSize, x, y, color, weight)
    local pushed = pushFont(weight or "SemiBold")
    pcall(ui.dwriteDrawText, text, fontSize, vec2(x, y), color)
    popFont(pushed)
end

local function jsonEscape(str)
    local s = tostring(str or "")
    s = string.gsub(s, "\\", "\\\\")
    s = string.gsub(s, '"', '\\"')
    s = string.gsub(s, "\r", "")
    s = string.gsub(s, "\n", " ")
    return s
end

local function reportPlayerPosition(dt)
    if POSITION_REPORT_URL == "" or not web or not web.post or not ac or not ac.getSim or not ac.getCar then
        return
    end
    posReportTimer = posReportTimer + dt
    if posReportTimer < 0.5 then
        return
    end
    local sim = ac.getSim()
    if not sim then
        return
    end
    local okMenu, inMenu = pcall(function() return sim.isInMainMenu end)
    local okRep, inReplay = pcall(function() return sim.isReplayActive end)
    if (okMenu and inMenu) or (okRep and inReplay) then
        return
    end
    local okCar, pCar = pcall(ac.getCar, 0)
    if not okCar or not pCar then
        return
    end
    local okPos, pos = pcall(function() return pCar.position end)
    if not okPos or not pos then
        return
    end
    local px = tonumber(pos.x) or 0.0
    local py = tonumber(pos.y) or 0.0
    local pz = tonumber(pos.z) or 0.0
    if math.abs(px) < 0.01 and math.abs(py) < 0.01 and math.abs(pz) < 0.01 then
        return
    end
    posReportTimer = 0.0
    local selfName = getCarName(0, pCar)
    if isAiOrTrafficName(selfName) then
        return
    end
    local okSpd, rawSpd = pcall(function() return pCar.speedKmh end)
    local spd = (okSpd and tonumber(rawSpd)) or 0.0
    local okSpl, rawSpl = pcall(function() return pCar.splinePosition end)
    local normPos = (okSpl and tonumber(rawSpl)) and math.max(0.0, math.min(1.0, tonumber(rawSpl))) or 0.0
    local body = string.format(
        '{"driver_name":"%s","world_pos":[%.2f,%.2f,%.2f],"speed_kph":%.1f,"normalized_pos":%.4f}',
        jsonEscape(selfName),
        px, py, pz, spd, normPos
    )
    pcall(web.post, POSITION_REPORT_URL, { ["Content-Type"] = "application/json" }, body, function() end)
end

local function updateDirector(dt)
    if not dt or dt <= 0 or dt > 0.5 then
        return
    end
    if not checkIsSpectator() then
        -- Regular player rigs do zero camera/UI work; only share live map coordinates
        reportPlayerPosition(dt)
        return
    end
    if DIRECTOR_MODE == "manual" then
        return
    end
    elapsed = elapsed + dt
    switchTimer = switchTimer + dt
    camTimer = camTimer + dt

    if not ac or not ac.getSim or not ac.getCar then
        return
    end
    local sim = ac.getSim()
    if not sim then
        return
    end
    local okMenu, inMenu = pcall(function() return sim.isInMainMenu end)
    if okMenu and inMenu then
        return
    end

    local humans = collectHumanCars(sim)
    if #humans == 0 then
        return
    end

    local focusedValid = false
    for _, h in ipairs(humans) do
        if h.index == focusedIdx then
            focusedValid = true
            break
        end
    end

    local interval = DIRECTOR_MODE == "leader" and math.max(LEADER_MIN_HOLD, SWITCH_INTERVAL) or SWITCH_INTERVAL
    if not focusedValid or switchTimer >= interval then
        switchTimer = 0.0
        local nextIdx = pickNextTarget(sim, humans)
        if nextIdx >= 1 then
            focusTargetCar(nextIdx)
            if CAMERA_MODE ~= "mix" then
                applyCameraMode(CAMERA_MODE)
            end
        end
    end

    if camTimer >= CAM_SWITCH_INTERVAL then
        camTimer = 0.0
        stepMixCamera()
    end
end

local function drawDirectorUI()
    if not checkIsSpectator() then
        return
    end
    if not ac or not ac.getSim or not ac.getCar or not ui then
        return
    end
    if focusedIdx < 1 then
        return
    end
    local sim = ac.getSim()
    if not sim then
        return
    end
    local okMenu, inMenu = pcall(function() return sim.isInMainMenu end)
    if okMenu and inMenu then
        return
    end

    local okCar, car = pcall(ac.getCar, focusedIdx)
    if not okCar or not car then
        return
    end

    local driverName = getCarName(focusedIdx, car)
    local okSpd, rawSpd = pcall(function() return car.speedKmh end)
    local speed = math.floor(((okSpd and tonumber(rawSpd)) or 0) + 0.5)
    local okGear, rawGear = pcall(function() return car.gear end)
    local gearNum = (okGear and tonumber(rawGear)) or 0
    local gearLabel = gearNum < 0 and "R" or (gearNum == 0 and "N" or tostring(math.floor(gearNum)))

    local screenH = 1080
    if ac.getUI then
        local okUI, uiState = pcall(ac.getUI)
        if okUI and uiState and uiState.windowSize and uiState.windowSize.y and uiState.windowSize.y > 0 then
            screenH = uiState.windowSize.y
        end
    end

    local boxW, boxH = 380, 74
    local winX, winY = 28, math.max(20, screenH - boxH - 28)

    ui.beginTransparentWindow("corsaConnectDirectorHUD", vec2(winX, winY), vec2(boxW, boxH), true)
    ui.drawRectFilled(vec2(0, 0), vec2(boxW, boxH), rgbm(0.04, 0.04, 0.06, 0.90), 12)
    ui.drawRectFilled(vec2(0, 12), vec2(4, boxH - 12), rgbm(1.0, 0.25, 0.14, 1.0), 2)
    ui.drawRect(vec2(0, 0), vec2(boxW, boxH), rgbm(1.0, 1.0, 1.0, 0.14), 12, nil, 1.2)

    -- LIVE badge + mode
    ui.drawRectFilled(vec2(16, 12), vec2(62, 29), rgbm(0.92, 0.16, 0.14, 0.95), 5)
    drawTextW("LIVE", 10, 25, 13, rgbm(1.0, 1.0, 1.0, 1.0), "Black")
    drawTextW(string.upper(DIRECTOR_MODE) .. "  •  " .. activeCameraLabel, 10, 70, 14, rgbm(0.75, 0.78, 0.84, 0.90), "Bold")

    -- Driver name + speed/gear
    drawTextW(driverName, 22, 16, 33, rgbm(1.0, 1.0, 1.0, 1.0), "Black")
    drawTextW(string.format("%d KM/H  •  G%s", speed, gearLabel), 13, boxW - 124, 41, rgbm(1.0, 0.65, 0.25, 0.95), "Bold")
    ui.endTransparentWindow()
end

function script.update(dt)
    local ok, err = pcall(updateDirector, dt)
    if not ok and not lastErrorLogged then
        lastErrorLogged = true
        if ac and ac.log then
            pcall(ac.log, "CorsaConnect Director error: " .. tostring(err))
        end
    end
end

function script.drawUI()
    pcall(drawDirectorUI)
end
"""


def normalize_director_mode(mode: str | None) -> str:
    if isinstance(mode, str):
        m = mode.strip().lower()
        if m in VALID_DIRECTOR_MODES:
            return m
    return "auto"


def normalize_camera_mode(mode: str | None) -> str:
    if isinstance(mode, str):
        m = mode.strip().lower()
        if m in VALID_CAMERA_MODES:
            return m
    return "mix"


def render_director_lua(
    director_mode: str = "auto",
    camera_mode: str = "mix",
    switch_interval_sec: int = 15,
    position_report_url: str = "",
) -> str:
    """Render the self-hosted CSP online Auto-Director Lua script."""
    import re

    d_mode = normalize_director_mode(director_mode)
    c_mode = normalize_camera_mode(camera_mode)
    interval = max(5, min(60, int(switch_interval_sec)))
    cleaned_pos_url = re.sub(r'["\\\r\n]+', "", str(position_report_url or "")).strip()
    return (
        _DIRECTOR_LUA_TEMPLATE
        .replace("__DIRECTOR_MODE__", d_mode)
        .replace("__CAMERA_MODE__", c_mode)
        .replace("__SWITCH_INTERVAL__", str(interval))
        .replace("__POSITION_REPORT_URL__", cleaned_pos_url)
    )
