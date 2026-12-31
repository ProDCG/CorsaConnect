"""Self-hosted CSP online Lua script generator for No Hesi-style overtake/near-miss scoring."""

from __future__ import annotations

import re

VALID_HUD_STYLES: tuple[str, ...] = ("nohesi", "ridge", "midnight")

_STYLE_PALETTES: dict[str, dict[str, str]] = {
    "nohesi": {
        "cardBg": "rgbm(0.04, 0.04, 0.06, 0.94)",
        "border": "rgbm(1.0, 1.0, 1.0, 0.14)",
        "topAccent": "nil",
        "heatCol": "rgbm(1.0, 0.45, 0.08, 1.0)",
        "multBg": "rgbm(0.49, 0.23, 0.93, 1.0)",
        "multText": "rgbm(1.0, 1.0, 1.0, 1.0)",
        "pillBg": "rgbm(0.98, 0.98, 0.99, 1.0)",
        "pillText": "rgbm(0.04, 0.04, 0.06, 1.0)",
        "lifeCol": "rgbm(0.18, 0.92, 0.24, 1.0)",
        "rank3Bg": "rgbm(0.49, 0.23, 0.93, 0.22)",
        "rank3Text": "rgbm(0.76, 0.56, 1.0, 1.0)",
        "labelCol": "rgbm(0.68, 0.70, 0.76, 0.92)",
        "pbCol": "rgbm(1.0, 0.84, 0.25, 0.95)",
    },
    "ridge": {
        "cardBg": "rgbm(0.06, 0.05, 0.05, 0.94)",
        "border": "rgbm(1.0, 0.25, 0.18, 0.30)",
        "topAccent": "rgbm(1.0, 0.19, 0.14, 1.0)",
        "heatCol": "rgbm(1.0, 0.32, 0.14, 1.0)",
        "multBg": "rgbm(0.92, 0.16, 0.14, 1.0)",
        "multText": "rgbm(1.0, 1.0, 1.0, 1.0)",
        "pillBg": "rgbm(0.99, 0.98, 0.96, 1.0)",
        "pillText": "rgbm(0.05, 0.04, 0.04, 1.0)",
        "lifeCol": "rgbm(1.0, 0.78, 0.12, 1.0)",
        "rank3Bg": "rgbm(0.92, 0.16, 0.14, 0.22)",
        "rank3Text": "rgbm(1.0, 0.45, 0.42, 1.0)",
        "labelCol": "rgbm(0.76, 0.71, 0.69, 0.92)",
        "pbCol": "rgbm(1.0, 0.80, 0.18, 0.95)",
    },
    "midnight": {
        "cardBg": "rgbm(0.03, 0.04, 0.10, 0.94)",
        "border": "rgbm(0.12, 0.84, 1.0, 0.32)",
        "topAccent": "rgbm(0.10, 0.86, 1.0, 1.0)",
        "heatCol": "rgbm(1.0, 0.18, 0.58, 1.0)",
        "multBg": "rgbm(0.06, 0.76, 0.94, 1.0)",
        "multText": "rgbm(0.03, 0.05, 0.10, 1.0)",
        "pillBg": "rgbm(0.97, 0.99, 1.0, 1.0)",
        "pillText": "rgbm(0.03, 0.04, 0.10, 1.0)",
        "lifeCol": "rgbm(0.16, 0.96, 0.82, 1.0)",
        "rank3Bg": "rgbm(1.0, 0.18, 0.58, 0.20)",
        "rank3Text": "rgbm(1.0, 0.48, 0.74, 1.0)",
        "labelCol": "rgbm(0.64, 0.74, 0.86, 0.92)",
        "pbCol": "rgbm(0.28, 0.92, 1.0, 0.95)",
    },
}

_LUA_TEMPLATE = r"""-- CorsaConnect No Hesi / Overtake Points HUD (CSP Online Server Script)
-- Compatible with LuaJIT / Lua 5.1 and CSP 0.1.77+ (tested target: CSP 0.2.11 / 0.3.x)

local REQUIRED_SPEED = __MIN_SPEED__
local HUD_TITLE = "__HUD_TITLE__"
local HUD_STYLE = "__HUD_STYLE__"
local SHOW_LEADERBOARD = __SHOW_LEADERBOARD__
local PENALTIES_ENABLED = __PENALTIES_ENABLED__
local SESSION_ID = "__SESSION_ID__"
local REPORT_URL = "__REPORT_URL__"
local COMBO_DURATION = 8.0
local SLOW_GRACE_TIME = 3.0
local PASS_COOLDOWN = 2.5
local POPUP_LIFETIME = 2.2
local MAX_POPUPS = 3
local MAX_COMBO = 25.0

local THEME = {
    cardBg = __THEME_CARD_BG__,
    border = __THEME_BORDER__,
    topAccent = __THEME_TOP_ACCENT__,
    heatCol = __THEME_HEAT_COL__,
    multBg = __THEME_MULT_BG__,
    multText = __THEME_MULT_TEXT__,
    pillBg = __THEME_PILL_BG__,
    pillText = __THEME_PILL_TEXT__,
    lifeCol = __THEME_LIFE_COL__,
    rank3Bg = __THEME_RANK3_BG__,
    rank3Text = __THEME_RANK3_TEXT__,
    labelCol = __THEME_LABEL_COL__,
    pbCol = __THEME_PB_COL__,
}

-- Session-scoped best score (resets to 0 on every fresh server launch / AC session switch)
local pb = 0

local score = 0.0
local combo = 1.0
local comboTimer = 0.0
local slowTimer = 0.0
local runTimer = 0.0
local liveSpeedMult = 1.0
local overtakeCount = 0
local nearMissCount = 0
local pitGrace = 1.5
local crashCooldown = 0.0
local flashRed = 0.0
local scorePulse = 0.0
local simTime = 0.0
local prevSpeed = 0.0
local recentPeakSpeed = 0.0
local peakDecayTimer = 0.0
local cutTimer = 0.0
local carStates = {}
local popups = {}
local drawErrLogged = false
local updateErrLogged = false
local lastSessionIndex = nil
local lastSessionType = nil

-- Live multiplayer leaderboard sync via CSP ac.OnlineEvent (scoped per server launch)
local LB_EVENT_KEY = (SESSION_ID ~= "" and ("corsaOvertakeV3_" .. SESSION_ID) or "corsaOvertakeV3")
local lbPeers = {}
local lbEvent = nil
local lbBroadcastTimer = 0.0
local lbLastSentScore = -1
local lbLastSentPB = -1
local lbLastSentCombo10 = -1
local reportTimer = 0.0
local posReportTimer = 0.0
local reportLastScore = -1
local reportLastPB = -1

do
    if ac and ac.OnlineEvent and ac.StructItem then
        local okEvt, evt = pcall(function()
            return ac.OnlineEvent({
                ac.StructItem.key(LB_EVENT_KEY),
                score = ac.StructItem.int32(),
                pb = ac.StructItem.int32(),
                combo10 = ac.StructItem.int16(),
            }, function(sender, data)
                if not sender or not data then
                    return
                end
                local idx = sender.index
                if type(idx) == "number" and idx >= 0 then
                    local sVal = tonumber(data.score) or 0
                    local pbVal = tonumber(data.pb) or 0
                    local cVal = tonumber(data.combo10) or 10
                    local senderName = nil
                    if ac and ac.getDriverName then
                        local okN, resN = pcall(ac.getDriverName, idx)
                        if okN and type(resN) == "string" and resN ~= "" then
                            senderName = resN
                        end
                    end
                    lbPeers[idx] = {
                        score = math.max(0, math.floor(sVal)),
                        pb = math.max(0, math.floor(pbVal)),
                        combo = math.max(1.0, cVal / 10.0),
                        driverName = senderName,
                        lastSeen = simTime,
                    }
                end
            end)
        end)
        if okEvt and evt ~= nil then
            lbEvent = evt
        end
    end
end

local function formatNumber(n)
    local rounded = math.floor((tonumber(n) or 0) + 0.5)
    local s = tostring(rounded)
    local formatted = s
    while true do
        local nextStr, count = string.gsub(formatted, "^(-?%d+)(%d%d%d)", "%1,%2")
        formatted = nextStr
        if count == 0 then
            break
        end
    end
    return formatted
end

local function formatTimer(seconds)
    local total = math.max(0, math.floor(tonumber(seconds) or 0))
    local mins = math.floor(total / 60)
    local secs = total - mins * 60
    return string.format("%02d:%02d", mins, secs)
end

local function jsonEscape(str)
    local s = tostring(str or "")
    s = string.gsub(s, "\\", "\\\\")
    s = string.gsub(s, '"', '\\"')
    s = string.gsub(s, "\r", "")
    s = string.gsub(s, "\n", " ")
    return s
end

local function isSpectatorName(name)
    if type(name) ~= "string" then
        return false
    end
    return string.lower(name) == "spectator"
end

local function reportScoreToOrchestrator(force)
    if REPORT_URL == "" or not web or not web.post then
        return
    end
    local selfName = ""
    if ac and ac.getDriverName then
        local okN, resN = pcall(ac.getDriverName, 0)
        if okN and type(resN) == "string" then
            selfName = resN
        end
    end
    if isSpectatorName(selfName) then
        return
    end
    local posJson = ""
    local speedKmh = 0.0
    local normPos = 0.0
    local hasValidPos = false
    if ac and ac.getCar then
        local okP, pCar = pcall(ac.getCar, 0)
        if okP and pCar then
            local okPos, pos = pcall(function() return pCar.position end)
            if okPos and pos then
                local px = tonumber(pos.x) or 0.0
                local py = tonumber(pos.y) or 0.0
                local pz = tonumber(pos.z) or 0.0
                if math.abs(px) >= 0.01 or math.abs(py) >= 0.01 or math.abs(pz) >= 0.01 then
                    hasValidPos = true
                    posJson = string.format(',"world_pos":[%.2f,%.2f,%.2f]', px, py, pz)
                end
            end
            local okSpd, sVal = pcall(function() return pCar.speedKmh end)
            if okSpd and tonumber(sVal) then
                speedKmh = tonumber(sVal)
            end
            local okSpl, spVal = pcall(function() return pCar.splinePosition end)
            if okSpl and tonumber(spVal) then
                normPos = math.max(0.0, math.min(1.0, tonumber(spVal)))
            end
        end
    end
    local curScore = math.max(0, math.floor(score))
    local curPB = math.max(0, math.floor(pb))
    local changed = (curScore ~= reportLastScore) or (curPB ~= reportLastPB)
    local shouldScoreSend = force or (changed and reportTimer >= 1.0) or (curScore > 0 and reportTimer >= 3.0)
    local shouldPosSend = hasValidPos and posReportTimer >= 0.5
    if not shouldScoreSend and not shouldPosSend then
        return
    end
    if curScore == 0 and curPB == 0 and not hasValidPos and not force then
        return
    end
    reportTimer = 0.0
    posReportTimer = 0.0
    reportLastScore = curScore
    reportLastPB = curPB
    local body = string.format(
        '{"driver_name":"%s","score":%d,"best_score":%d,"combo":%.2f,"overtakes":%d,"near_misses":%d,"session_id":"%s","speed_kph":%.1f,"normalized_pos":%.4f%s}',
        jsonEscape(selfName),
        curScore,
        curPB,
        combo,
        overtakeCount,
        nearMissCount,
        jsonEscape(SESSION_ID),
        speedKmh,
        normPos,
        posJson
    )
    pcall(web.post, REPORT_URL, { ["Content-Type"] = "application/json" }, body, function() end)
end

local function broadcastScore(force)
    if not lbEvent then
        return
    end
    local curScore = math.max(0, math.floor(score))
    local curPB = math.max(0, math.floor(pb))
    local curCombo10 = math.max(10, math.floor(combo * 10.0 + 0.5))
    local changed = (curScore ~= lbLastSentScore) or (curPB ~= lbLastSentPB) or (curCombo10 ~= lbLastSentCombo10)
    if not force and not (changed and lbBroadcastTimer >= 1.0) and lbBroadcastTimer < 4.0 then
        return
    end
    lbBroadcastTimer = 0.0
    lbLastSentScore = curScore
    lbLastSentPB = curPB
    lbLastSentCombo10 = curCombo10
    pcall(lbEvent, {
        score = curScore,
        pb = curPB,
        combo10 = curCombo10,
    })
end

local function pushPopup(text, color)
    table.insert(popups, 1, {
        text = text,
        color = color,
        age = 0.0,
    })
    while #popups > MAX_POPUPS do
        table.remove(popups)
    end
end

local function bankScoreAndReset(endReasonText, endColor)
    local finalScore = math.floor(score)
    local isNewPB = false
    if finalScore > pb then
        pb = finalScore
        isNewPB = true
    end
    if finalScore > 0 then
        if endReasonText and endReasonText ~= "" then
            pushPopup(endReasonText, endColor)
        end
        if isNewPB then
            pushPopup("NEW PB! " .. formatNumber(pb), rgbm(1.0, 0.84, 0.2, 1.0))
        end
    end
    score = 0.0
    combo = 1.0
    comboTimer = 0.0
    slowTimer = 0.0
    runTimer = 0.0
    cutTimer = 0.0
    overtakeCount = 0
    nearMissCount = 0
    broadcastScore(true)
    reportScoreToOrchestrator(true)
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

local function isAiOrTrafficCar(carIdx, carObj, name)
    if carObj then
        local okAi, isAi = pcall(function() return carObj.isAIControlled end)
        if okAi and isAi then
            return true
        end
    end
    if isAiOrTrafficName(name) then
        return true
    end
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

local function getCarDisplayName(carIdx, carObj)
    local name = nil
    if ac and ac.getDriverName then
        local okN, res = pcall(ac.getDriverName, carIdx)
        if okN and type(res) == "string" and res ~= "" then
            name = res
        end
    end
    if not name and carObj and type(carObj.driverName) == "string" and carObj.driverName ~= "" then
        name = carObj.driverName
    end
    if not name then
        name = "Player " .. tostring(carIdx + 1)
    end
    return name
end

local function truncateName(name, maxLen)
    if #name > maxLen then
        return string.sub(name, 1, maxLen)
    end
    return name
end

local function avatarColor(idx)
    local palette = {
        rgbm(0.95, 0.72, 0.16, 1.0),
        rgbm(0.16, 0.80, 0.72, 1.0),
        rgbm(0.58, 0.32, 0.96, 1.0),
        rgbm(0.95, 0.34, 0.42, 1.0),
        rgbm(0.24, 0.64, 0.98, 1.0),
        rgbm(0.42, 0.88, 0.36, 1.0),
    }
    return palette[(idx % #palette) + 1]
end

local function comboColor(c)
    if c >= 8.0 then
        return rgbm(1.0, 0.22, 0.58, 1.0)
    elseif c >= 4.0 then
        return rgbm(1.0, 0.82, 0.18, 1.0)
    elseif c >= 2.0 then
        return rgbm(0.18, 0.88, 1.0, 1.0)
    end
    return THEME.multBg
end

local function pushFont(weight)
    if ui.pushDWriteFont then
        local ok = pcall(ui.pushDWriteFont, "Segoe UI:@System;Weight=" .. weight)
        return ok
    end
    return false
end

local function popFont(pushed)
    if pushed and ui.popDWriteFont then
        pcall(ui.popDWriteFont)
    end
end

local function measureTextW(text, fontSize)
    local textW = 0
    if ui.measureDWriteText then
        local okM, measured = pcall(ui.measureDWriteText, text, fontSize)
        if okM and measured and measured.x then
            textW = measured.x
        end
    end
    return textW
end

local function drawTextW(text, fontSize, x, y, color, weight)
    local pushed = pushFont(weight or "SemiBold")
    pcall(ui.dwriteDrawText, text, fontSize, vec2(x, y), color)
    popFont(pushed)
end

local function drawCenteredTextW(text, fontSize, centerX, y, color, weight)
    local pushed = pushFont(weight or "SemiBold")
    local w = measureTextW(text, fontSize)
    pcall(ui.dwriteDrawText, text, fontSize, vec2(centerX - w * 0.5, y), color)
    popFont(pushed)
end

local function drawRightTextW(text, fontSize, rightX, y, color, weight)
    local pushed = pushFont(weight or "Bold")
    local w = measureTextW(text, fontSize)
    pcall(ui.dwriteDrawText, text, fontSize, vec2(rightX - w, y), color)
    popFont(pushed)
end

local function drawHeatIcon(cx, cy, col)
    -- Compact 4-way spark emblem above the left heat meter bars
    if ui.drawCircleFilled then
        ui.drawCircleFilled(vec2(cx, cy), 3.0, col)
    else
        ui.drawRectFilled(vec2(cx - 2.5, cy - 2.5), vec2(cx + 2.5, cy + 2.5), col, 2)
    end
    ui.drawRectFilled(vec2(cx - 1.0, cy - 6.5), vec2(cx + 1.0, cy - 3.8), col, 1)
    ui.drawRectFilled(vec2(cx - 1.0, cy + 3.8), vec2(cx + 1.0, cy + 6.5), col, 1)
    ui.drawRectFilled(vec2(cx - 6.5, cy - 1.0), vec2(cx - 3.8, cy + 1.0), col, 1)
    ui.drawRectFilled(vec2(cx + 3.8, cy - 1.0), vec2(cx + 6.5, cy + 1.0), col, 1)
end

local function drawHeartIcon(cx, cy, col)
    -- Compact heart emblem above the right combo-life bars
    if ui.drawCircleFilled then
        ui.drawCircleFilled(vec2(cx - 2.6, cy - 1.5), 2.8, col)
        ui.drawCircleFilled(vec2(cx + 2.6, cy - 1.5), 2.8, col)
    else
        ui.drawRectFilled(vec2(cx - 5.0, cy - 4.0), vec2(cx - 0.3, cy + 0.5), col, 2)
        ui.drawRectFilled(vec2(cx + 0.3, cy - 4.0), vec2(cx + 5.0, cy + 0.5), col, 2)
    end
    if ui.drawTriangleFilled then
        ui.drawTriangleFilled(vec2(cx - 5.1, cy - 0.2), vec2(cx + 5.1, cy - 0.2), vec2(cx, cy + 5.2), col)
    else
        ui.drawRectFilled(vec2(cx - 3.0, cy - 1.0), vec2(cx + 3.0, cy + 3.0), col, 2)
    end
end

local function drawMiniBarIcon(x, y, col)
    ui.drawRectFilled(vec2(x, y + 5), vec2(x + 3, y + 12), col, 1)
    ui.drawRectFilled(vec2(x + 4.5, y + 1), vec2(x + 7.5, y + 12), col, 1)
    ui.drawRectFilled(vec2(x + 9, y + 4), vec2(x + 12, y + 12), col, 1)
end

local function updateInner(dt)
    if not dt or dt <= 0 or dt > 0.5 then
        return
    end
    simTime = simTime + dt
    lbBroadcastTimer = lbBroadcastTimer + dt
    reportTimer = reportTimer + dt
    posReportTimer = posReportTimer + dt

    -- Advance visual timers and popups even while waiting between events
    if pitGrace > 0 then
        pitGrace = math.max(0.0, pitGrace - dt)
    end
    if crashCooldown > 0 then
        crashCooldown = math.max(0.0, crashCooldown - dt)
    end
    if flashRed > 0 then
        flashRed = math.max(0.0, flashRed - dt * 1.8)
    end
    if scorePulse > 0 then
        scorePulse = math.max(0.0, scorePulse - dt * 3.0)
    end
    for i = #popups, 1, -1 do
        popups[i].age = popups[i].age + dt
        if popups[i].age >= POPUP_LIFETIME then
            table.remove(popups, i)
        end
    end

    if not ac or not ac.getSim or not ac.getCar then
        return
    end
    local sim = ac.getSim()
    local player = ac.getCar(0)
    if not sim or not player then
        return
    end
    local okSessIdx, curSessIdx = pcall(function() return sim.currentSessionIndex end)
    if not okSessIdx then
        curSessIdx = nil
    end
    local okSessType, curSessType = pcall(function() return sim.raceSessionType end)
    if not okSessType then
        curSessType = nil
    end
    if (lastSessionIndex ~= nil and curSessIdx ~= nil and curSessIdx ~= lastSessionIndex)
        or (lastSessionType ~= nil and curSessType ~= nil and curSessType ~= lastSessionType) then
        pb = 0
        score = 0.0
        combo = 1.0
        comboTimer = 0.0
        slowTimer = 0.0
        runTimer = 0.0
        cutTimer = 0.0
        overtakeCount = 0
        nearMissCount = 0
        lbPeers = {}
        carStates = {}
        popups = {}
        lbLastSentScore = -1
        lbLastSentPB = -1
        lbLastSentCombo10 = -1
        broadcastScore(true)
    end
    lastSessionIndex = curSessIdx
    lastSessionType = curSessType
    if sim.isReplayActive or sim.isInMainMenu or sim.isPaused then
        return
    end
    -- Skip scoring on the ghost Spectator client
    if ac.getDriverName then
        local okSelf, selfName = pcall(ac.getDriverName, 0)
        if okSelf and isSpectatorName(selfName) then
            return
        end
    end

    -- Pit / spawn protection
    if player.isInPit or player.isInPitlane then
        if score > 0 then
            bankScoreAndReset(nil, nil)
        else
            runTimer = 0.0
        end
        cutTimer = 0.0
        prevSpeed = 0.0
        recentPeakSpeed = 0.0
        peakDecayTimer = 0.0
        carStates = {}
        pitGrace = 1.5
        broadcastScore(false)
        return
    end

    local speed = player.speedKmh or 0.0
    liveSpeedMult = math.min(2.25, 1.0 + math.max(0.0, (speed - 120.0) / 160.0))

    -- Rolling peak speed over a short window to distinguish real impacts from curb jitter
    if speed > recentPeakSpeed then
        recentPeakSpeed = speed
        peakDecayTimer = 0.15
    else
        peakDecayTimer = peakDecayTimer - dt
        if peakDecayTimer <= 0.0 then
            recentPeakSpeed = math.max(speed, recentPeakSpeed - dt * 140.0)
        end
    end
    local speedDrop = math.max(0.0, math.max(prevSpeed, recentPeakSpeed) - speed)
    prevSpeed = speed

    -- Collision / crash reset (filters out harmless curb/bollard taps)
    local cw = player.collidedWith
    local depth = player.collisionDepth or 0.0
    local carImpact = (cw ~= nil and cw > 0) and (depth > 0.015 or speedDrop >= 8.0)
    local wallImpact = (cw == 0 and (depth > 0.08 or (depth > 0.025 and speedDrop >= 15.0) or speedDrop >= 25.0))
        or (cw == nil and depth > 0.08)
    local collided = carImpact or wallImpact
    if pitGrace <= 0.0 and crashCooldown <= 0.0 and collided then
        if score > 0 then
            bankScoreAndReset("CRASHED! SCORE RESET", rgbm(1.0, 0.25, 0.25, 1.0))
            flashRed = 1.0
        end
        crashCooldown = 1.5
    end

    -- Corner-cut reset mirrors group penalties_enabled setting
    if PENALTIES_ENABLED then
        local outside = player.wheelsOutside or 0
        if score > 0.0 and outside >= 3 then
            cutTimer = cutTimer + dt
            if cutTimer >= 0.45 then
                bankScoreAndReset("CORNER CUT! SCORE RESET", rgbm(1.0, 0.55, 0.15, 1.0))
                flashRed = 0.8
                cutTimer = 0.0
            end
        else
            cutTimer = 0.0
        end
    else
        cutTimer = 0.0
    end

    -- Speed threshold, combo decay, and high-speed pace points
    if speed >= REQUIRED_SPEED then
        slowTimer = 0.0
        if comboTimer > 0.0 then
            comboTimer = math.max(0.0, comboTimer - dt)
            if comboTimer <= 0.0 then
                combo = 1.0
            end
        end
        if score > 0.0 or speed >= 140.0 then
            local paceRate = 6.0
            if speed >= 230.0 then
                paceRate = 35.0
            elseif speed >= 160.0 then
                paceRate = 18.0
            end
            score = score + paceRate * combo * dt
            runTimer = runTimer + dt
            local whole = math.floor(score)
            if whole > pb then
                pb = whole
            end
        end
    else
        if score > 0.0 then
            runTimer = runTimer + dt
            slowTimer = slowTimer + dt
            if slowTimer >= SLOW_GRACE_TIME then
                bankScoreAndReset("TOO SLOW! RUN ENDED", rgbm(1.0, 0.68, 0.15, 1.0))
            end
        end
    end

    -- Periodic leaderboard sync
    broadcastScore(false)
    reportScoreToOrchestrator(false)

    -- Overtake / near-miss detection across all other cars
    local pPos = player.position
    local pLook = player.look
    if not pPos or not pLook then
        return
    end

    local lx = pLook.x or 0.0
    local ly = pLook.y or 0.0
    local lz = pLook.z or 0.0
    local lLen = math.sqrt(lx * lx + ly * ly + lz * lz)
    if lLen < 0.001 then
        return
    end
    lx = lx / lLen
    ly = ly / lLen
    lz = lz / lLen

    local pWidth = 1.85
    if player.aabbSize and type(player.aabbSize.x) == "number" and player.aabbSize.x > 0.5 then
        pWidth = player.aabbSize.x
    end

    local carsCount = sim.carsCount or 1
    for i = 1, carsCount - 1 do
        local other = ac.getCar(i)
        local st = carStates[i]
        if not st then
            st = { approaching = false, minLat = 99.0, lastPass = -99.0 }
            carStates[i] = st
        end

        if other and other.isConnected and other.isActive
            and not other.isInPit and not other.isInPitlane
            and other.position then
            local oPos = other.position
            local dx = (oPos.x or 0.0) - (pPos.x or 0.0)
            local dy = (oPos.y or 0.0) - (pPos.y or 0.0)
            local dz = (oPos.z or 0.0) - (pPos.z or 0.0)

            -- Ignore cars on different highway decks / overpasses
            if math.abs(dy) <= 4.0 then
                local fwd = dx * lx + dy * ly + dz * lz
                local distSq = dx * dx + dy * dy + dz * dz
                local lat = math.sqrt(math.max(0.0, distSq - fwd * fwd))

                if fwd > 0.5 and fwd < 14.0 and lat < 6.8 then
                    st.approaching = true
                    if lat < st.minLat then
                        st.minLat = lat
                    end
                elseif st.approaching and fwd >= -1.5 and fwd <= 0.5 then
                    if lat < st.minLat then
                        st.minLat = lat
                    end
                elseif st.approaching and fwd < -1.5 and fwd > -15.0 then
                    local minLatSeen = math.min(st.minLat or lat, lat)
                    st.approaching = false
                    st.minLat = 99.0

                    local cooldownReady = (simTime - (st.lastPass or -99.0)) > PASS_COOLDOWN
                    if cooldownReady and speed >= REQUIRED_SPEED then
                        local isOncoming = false
                        if other.look then
                            local ox = other.look.x or 0.0
                            local oy = other.look.y or 0.0
                            local oz = other.look.z or 0.0
                            local oLen = math.sqrt(ox * ox + oy * oy + oz * oz)
                            if oLen >= 0.001 then
                                local dirDot = lx * (ox / oLen) + ly * (oy / oLen) + lz * (oz / oLen)
                                isOncoming = dirDot < -0.35
                            end
                        end

                        local otherSpeed = other.speedKmh or 0.0
                        if isOncoming or speed > (otherSpeed + 8.0) then
                            local oWidth = 1.85
                            if other.aabbSize and type(other.aabbSize.x) == "number" and other.aabbSize.x > 0.5 then
                                oWidth = other.aabbSize.x
                            end
                            local combinedHalfW = math.max(1.4, math.min(2.4, (pWidth + oWidth) * 0.5))
                            local gap = math.max(0.0, minLatSeen - combinedHalfW)

                            local tier = nil
                            local basePts = 0
                            local comboGain = 0.0
                            local color = nil
                            local isNear = false

                            if gap < 0.85 then
                                tier = "NO HESI!"
                                basePts = 350
                                comboGain = 0.50
                                color = rgbm(1.0, 0.2, 0.65, 1.0)
                                isNear = true
                            elseif gap < 1.85 then
                                tier = "NEAR MISS!"
                                basePts = 220
                                comboGain = 0.35
                                color = rgbm(0.15, 0.9, 1.0, 1.0)
                                isNear = true
                            elseif gap < 3.0 then
                                tier = "CLOSE CALL!"
                                basePts = 140
                                comboGain = 0.25
                                color = rgbm(1.0, 0.8, 0.15, 1.0)
                            elseif gap < 5.0 then
                                tier = "OVERTAKE"
                                basePts = 80
                                comboGain = 0.15
                                color = rgbm(0.35, 1.0, 0.55, 1.0)
                            end

                            if tier ~= nil then
                                local speedMult = math.min(2.25, 1.0 + math.max(0.0, (speed - 120.0) / 160.0))
                                local oncomingMult = isOncoming and 1.5 or 1.0
                                local pts = math.floor(basePts * speedMult * oncomingMult * combo)
                                score = score + pts
                                combo = math.min(MAX_COMBO, combo + comboGain)
                                comboTimer = COMBO_DURATION
                                overtakeCount = overtakeCount + 1
                                if isNear then
                                    nearMissCount = nearMissCount + 1
                                end
                                scorePulse = 1.0
                                st.lastPass = simTime

                                local whole = math.floor(score)
                                local hitNewPB = false
                                if whole > pb then
                                    pb = whole
                                    hitNewPB = true
                                end

                                local label = isOncoming and ("ONCOMING " .. tier) or tier
                                pushPopup(label .. " +" .. formatNumber(pts), color)
                                broadcastScore(hitNewPB or true)
                                reportScoreToOrchestrator(hitNewPB)
                            end
                        end
                    end
                elseif lat > 12.0 or fwd > 22.0 or fwd < -15.0 then
                    st.approaching = false
                    st.minLat = 99.0
                end
            else
                st.approaching = false
                st.minLat = 99.0
            end
        else
            st.approaching = false
            st.minLat = 99.0
        end
    end
end

local function buildLeaderboardRows(sim, player)
    local rows = {}
    local selfName = getCarDisplayName(0, player)
    local selfBest = math.max(math.floor(score), math.floor(pb))
    table.insert(rows, {
        carIdx = 0,
        name = truncateName(selfName, 20),
        score = selfBest,
        isSelf = true,
    })

    local carsCount = (sim and sim.carsCount) or 1
    for i = 1, carsCount - 1 do
        local other = ac.getCar(i)
        if other and other.isConnected then
            local name = getCarDisplayName(i, other)
            if not isAiOrTrafficCar(i, other, name) then
                local peer = lbPeers[i]
                local peerScore = 0
                if peer and (not peer.driverName or peer.driverName == name) then
                    peerScore = math.max(peer.score or 0, peer.pb or 0)
                end
                table.insert(rows, {
                    carIdx = i,
                    name = truncateName(name, 20),
                    score = peerScore,
                    isSelf = false,
                })
            end
        end
    end

    table.sort(rows, function(a, b)
        if a.score ~= b.score then
            return a.score > b.score
        end
        if a.isSelf ~= b.isSelf then
            return a.isSelf
        end
        return a.name < b.name
    end)

    local top = {}
    for i = 1, math.min(5, #rows) do
        top[i] = rows[i]
    end
    return top
end

local function drawHudContents(sim, player, cardW, cardH, cardY)
    local speed = math.floor((player.speedKmh or 0.0) + 0.5)
    local cCol = comboColor(combo)
    local cardX1, cardY1 = 0, cardY
    local cardX2, cardY2 = cardW, cardY + cardH

    -- Main obsidian card background
    local bgCol = THEME.cardBg
    if flashRed > 0.01 then
        bgCol = rgbm(
            math.min(1.0, bgCol.r + 0.42 * flashRed),
            bgCol.g,
            bgCol.b,
            0.96
        )
    end
    ui.drawRectFilled(vec2(cardX1, cardY1), vec2(cardX2, cardY2), bgCol, 16)

    -- Optional top accent bar (Ridge Apex / Midnight Neon)
    if THEME.topAccent ~= nil then
        ui.drawRectFilled(vec2(cardX1 + 22, cardY1), vec2(cardX2 - 22, cardY1 + 3), THEME.topAccent, 2)
    end

    -- Outer border (red flash on crash, subtle combo glow when active)
    local borderCol = THEME.border
    if flashRed > 0.01 then
        borderCol = rgbm(1.0, 0.22, 0.22, 0.65 + 0.35 * flashRed)
    elseif comboTimer > 0.0 then
        borderCol = rgbm(cCol.r, cCol.g, cCol.b, 0.42 + 0.35 * scorePulse)
    end
    ui.drawRect(vec2(cardX1, cardY1), vec2(cardX2, cardY2), borderCol, 16, nil, 1.5)

    -- Left icon + 4-segment orange/accent heat meter (x=16..28)
    local heatActive = 0
    if speed >= REQUIRED_SPEED then
        heatActive = 1
        if speed >= 130 or combo >= 2.0 then
            heatActive = 2
        end
        if speed >= 180 or combo >= 4.0 then
            heatActive = 3
        end
        if speed >= 230 or combo >= 6.0 then
            heatActive = 4
        end
    end
    local heatIconCol = heatActive > 0 and THEME.heatCol or rgbm(THEME.heatCol.r, THEME.heatCol.g, THEME.heatCol.b, 0.45)
    drawHeatIcon(22, cardY1 + 22, heatIconCol)
    local dimTrack = rgbm(1.0, 1.0, 1.0, 0.12)
    for seg = 1, 4 do
        local sy1 = cardY1 + 36 + (seg - 1) * 20
        local sy2 = sy1 + 16
        local rankFromBottom = 5 - seg
        local segCol = (rankFromBottom <= heatActive) and THEME.heatCol or dimTrack
        ui.drawRectFilled(vec2(16, sy1), vec2(28, sy2), segCol, 3)
    end

    -- Left vertical divider
    ui.drawRectFilled(vec2(40, cardY1 + 18), vec2(41, cardY1 + 108), rgbm(1.0, 1.0, 1.0, 0.12), 0)

    -- Top 3 telemetry columns (Combo / Speed / Timer)
    local whiteTxt = rgbm(1.0, 1.0, 1.0, 1.0)
    -- Col 1: Combo / Passes
    drawCenteredTextW(string.format("%dX", overtakeCount), 18, 90, cardY1 + 14, whiteTxt, "Black")
    drawCenteredTextW("Combo", 10.5, 90, cardY1 + 36, THEME.labelCol, "SemiBold")

    -- Divider 1
    ui.drawRectFilled(vec2(134, cardY1 + 18), vec2(135, cardY1 + 48), rgbm(1.0, 1.0, 1.0, 0.14), 0)

    -- Col 2: Speed Multiplier + KM/H
    local spdLabelCol = speed >= REQUIRED_SPEED and THEME.labelCol or rgbm(0.55, 0.58, 0.65, 0.72)
    drawCenteredTextW(string.format("%.1fX", liveSpeedMult), 18, 177, cardY1 + 14, whiteTxt, "Black")
    drawCenteredTextW(string.format("%d KM/H", speed), 10.5, 177, cardY1 + 36, spdLabelCol, "SemiBold")

    -- Divider 2
    ui.drawRectFilled(vec2(220, cardY1 + 18), vec2(221, cardY1 + 48), rgbm(1.0, 1.0, 1.0, 0.14), 0)

    -- Col 3: Run Timer (or SLOW warning countdown)
    if slowTimer > 0.0 then
        local remain = math.max(0.0, SLOW_GRACE_TIME - slowTimer)
        drawCenteredTextW(string.format("%.1fs", remain), 18, 262, cardY1 + 14, rgbm(1.0, 0.36, 0.28, 1.0), "Black")
        drawCenteredTextW("Slow!", 10.5, 262, cardY1 + 36, rgbm(1.0, 0.45, 0.35, 0.95), "Bold")
    else
        drawCenteredTextW(formatTimer(runTimer), 18, 262, cardY1 + 14, whiteTxt, "Black")
        drawCenteredTextW("Timer", 10.5, 262, cardY1 + 36, THEME.labelCol, "SemiBold")
    end

    -- Vibrant multiplier tile (x=306..396, y=12..56 relative to card)
    local multFill = THEME.multBg
    if scorePulse > 0.05 then
        multFill = rgbm(
            math.min(1.0, multFill.r + 0.20 * scorePulse),
            math.min(1.0, multFill.g + 0.20 * scorePulse),
            math.min(1.0, multFill.b + 0.20 * scorePulse),
            1.0
        )
    end
    ui.drawRectFilled(vec2(306, cardY1 + 12), vec2(396, cardY1 + 56), multFill, 10)
    if combo >= 4.0 then
        ui.drawRect(vec2(306, cardY1 + 12), vec2(396, cardY1 + 56), rgbm(cCol.r, cCol.g, cCol.b, 0.85), 10, nil, 1.5)
    end
    drawCenteredTextW(string.format("%.1fX", combo), 25, 351, cardY1 + 17, THEME.multText, "Black")

    -- HERO SOLID BRIGHT WHITE SCORE PILL (x=48..396, y=64..114 relative to card)
    local pillFill = THEME.pillBg
    if scorePulse > 0.05 then
        pillFill = rgbm(1.0, 1.0, 1.0, 1.0)
    end
    ui.drawRectFilled(vec2(48, cardY1 + 64), vec2(396, cardY1 + 114), pillFill, 10)

    local heroText = formatNumber(math.floor(score)) .. " PTS"
    local heroSize = 30
    local heroYOffset = 71
    if #heroText > 15 then
        heroSize = 22
        heroYOffset = 76
    elseif #heroText > 12 then
        heroSize = 26
        heroYOffset = 74
    end
    drawCenteredTextW(heroText, heroSize, 222, cardY1 + heroYOffset, THEME.pillText, "Black")

    -- Right vertical divider
    ui.drawRectFilled(vec2(402, cardY1 + 18), vec2(403, cardY1 + 108), rgbm(1.0, 1.0, 1.0, 0.12), 0)

    -- Right heart icon + 2 segmented combo-life timer bars (x=412..424)
    local lifeCol = slowTimer > 0.0 and rgbm(1.0, 0.34, 0.24, 1.0) or THEME.lifeCol
    local comboRatio = comboTimer > 0.0 and math.max(0.0, math.min(1.0, comboTimer / COMBO_DURATION)) or 0.0
    local heartCol = comboRatio > 0.0 and lifeCol or rgbm(lifeCol.r, lifeCol.g, lifeCol.b, 0.45)
    drawHeartIcon(418, cardY1 + 22, heartCol)

    -- Bottom segment fills for 0..0.5, top segment fills for 0.5..1.0
    local botY1, botY2 = cardY1 + 77, cardY1 + 112
    local topY1, topY2 = cardY1 + 36, cardY1 + 71
    ui.drawRectFilled(vec2(412, topY1), vec2(424, topY2), dimTrack, 4)
    ui.drawRectFilled(vec2(412, botY1), vec2(424, botY2), dimTrack, 4)
    if comboRatio > 0.0 then
        local botFrac = math.min(1.0, comboRatio * 2.0)
        local botH = math.floor((botY2 - botY1) * botFrac + 0.5)
        if botH > 2 then
            ui.drawRectFilled(vec2(412, botY2 - botH), vec2(424, botY2), lifeCol, 4)
        end
        if comboRatio > 0.5 then
            local topFrac = math.min(1.0, (comboRatio - 0.5) * 2.0)
            local topH = math.floor((topY2 - topY1) * topFrac + 0.5)
            if topH > 2 then
                ui.drawRectFilled(vec2(412, topY2 - topH), vec2(424, topY2), lifeCol, 4)
            end
        end
    end

    -- Optional Server Leaderboard card stacked cleanly below the Score Card
    local feedBaseY = cardY2 + 12
    if SHOW_LEADERBOARD then
        local topRows = buildLeaderboardRows(sim, player)
        local visibleRows = math.max(1, #topRows)
        local lbX1, lbY1 = 0, cardY2 + 10
        local lbX2, lbY2 = cardW, lbY1 + 42 + visibleRows * 26 + 6
        ui.drawRectFilled(vec2(lbX1, lbY1), vec2(lbX2, lbY2), THEME.cardBg, 16)
        if THEME.topAccent ~= nil then
            ui.drawRectFilled(vec2(lbX1 + 20, lbY1), vec2(lbX2 - 20, lbY1 + 3), THEME.topAccent, 2)
        end
        ui.drawRect(vec2(lbX1, lbY1), vec2(lbX2, lbY2), THEME.border, 16, nil, 1.5)

        drawMiniBarIcon(lbX1 + 14, lbY1 + 12, whiteTxt)
        drawTextW("Server Leaderboard", 13.5, lbX1 + 32, lbY1 + 10, whiteTxt, "Bold")
        ui.drawRectFilled(vec2(lbX1 + 10, lbY1 + 34), vec2(lbX2 - 10, lbY1 + 35), rgbm(1.0, 1.0, 1.0, 0.08), 0)

        for r = 1, visibleRows do
            local entry = topRows[r]
            local ry1 = lbY1 + 41 + (r - 1) * 26
            local ry2 = ry1 + 23
            local rowBg = rgbm(1.0, 1.0, 1.0, 0.04)
            local rankCol = rgbm(0.82, 0.84, 0.88, 0.90)
            if r == 1 then
                rowBg = rgbm(0.96, 0.77, 0.24, 0.14)
                rankCol = rgbm(0.96, 0.77, 0.24, 1.0)
            elseif r == 2 then
                rowBg = rgbm(0.18, 0.83, 0.75, 0.13)
                rankCol = rgbm(0.18, 0.83, 0.75, 1.0)
            elseif r == 3 then
                rowBg = THEME.rank3Bg
                rankCol = THEME.rank3Text
            end
            ui.drawRectFilled(vec2(lbX1 + 8, ry1), vec2(lbX2 - 8, ry2), rowBg, 6)

            if entry then
                if entry.isSelf then
                    ui.drawRect(
                        vec2(lbX1 + 8, ry1),
                        vec2(lbX2 - 8, ry2),
                        rgbm(THEME.multBg.r, THEME.multBg.g, THEME.multBg.b, 0.65),
                        6,
                        nil,
                        1.0
                    )
                end
                drawTextW("#" .. tostring(r), 10.5, lbX1 + 14, ry1 + 4, rankCol, "Bold")

                -- Monogram avatar badge
                local avCol = avatarColor(entry.carIdx)
                if ui.drawCircleFilled then
                    ui.drawCircleFilled(vec2(lbX1 + 43, ry1 + 11.5), 7.5, avCol)
                else
                    ui.drawRectFilled(vec2(lbX1 + 35.5, ry1 + 4), vec2(lbX1 + 50.5, ry1 + 19), avCol, 7)
                end
                local initial = string.upper(string.sub(entry.name, 1, 1))
                drawCenteredTextW(initial, 9.5, lbX1 + 43, ry1 + 4.5, rgbm(0.04, 0.04, 0.06, 1.0), "Black")

                local nameCol = entry.isSelf and whiteTxt or (r == 3 and THEME.rank3Text or rgbm(0.90, 0.92, 0.96, 0.95))
                drawTextW(entry.name, 11, lbX1 + 56, ry1 + 4, nameCol, entry.isSelf and "Bold" or "SemiBold")
                drawRightTextW(formatNumber(entry.score), 11, lbX2 - 16, ry1 + 4, r == 3 and THEME.rank3Text or whiteTxt, "Bold")
            end
        end
        feedBaseY = lbY2 + 12
    end

    -- Floating pop-up callout feed below the bottom-most HUD card
    for idx = 1, #popups do
        local p = popups[idx]
        local t = math.max(0.0, math.min(1.0, p.age / POPUP_LIFETIME))
        local alpha = 1.0
        if t > 0.65 then
            alpha = math.max(0.0, 1.0 - (t - 0.65) / 0.35)
        end
        local driftY = (1.0 - t) * 8.0
        local rowY = feedBaseY + (idx - 1) * 30 - driftY
        local pushed = pushFont("Black")
        local textW = measureTextW(p.text, 14)
        local halfPill = math.floor(textW * 0.5) + 14
        local centerX = cardW * 0.5
        ui.drawRectFilled(
            vec2(centerX - halfPill, rowY - 2),
            vec2(centerX + halfPill, rowY + 22),
            rgbm(0.04, 0.04, 0.06, 0.86 * alpha),
            8
        )
        pcall(
            ui.dwriteDrawText,
            p.text,
            14,
            vec2(centerX - textW * 0.5, rowY + 1),
            rgbm(p.color.r, p.color.g, p.color.b, alpha)
        )
        popFont(pushed)
    end
end

local function drawUIInner()
    if not ac or not ac.getSim or not ac.getCar or not ui then
        return
    end
    local sim = ac.getSim()
    local player = ac.getCar(0)
    if not sim or not player then
        return
    end
    if sim.isReplayActive or sim.isInMainMenu then
        return
    end
    if ac.getDriverName then
        local okSelf, selfName = pcall(ac.getDriverName, 0)
        if okSelf and isSpectatorName(selfName) then
            return
        end
    end

    local screenW = nil
    if ac.getUI then
        local okUI, uiState = pcall(ac.getUI)
        if okUI and uiState and uiState.windowSize and uiState.windowSize.x and uiState.windowSize.x > 0 then
            screenW = uiState.windowSize.x
        end
    end
    if not screenW and sim.windowWidth and sim.windowWidth > 0 then
        screenW = sim.windowWidth
    end
    if not screenW then
        screenW = 1920
    end

    local cardW = 440
    local cardH = 126
    local cardY = 0
    local winW = cardW
    local winH = SHOW_LEADERBOARD and 428 or 248
    -- Anchor score card and stacked leaderboard to the top-right, clear of the center mirror
    local winX = math.max(8, screenW - winW - 24)
    local winY = 20

    ui.beginTransparentWindow("corsaConnectOvertakeHUD", vec2(winX, winY), vec2(winW, winH), true)
    local okDraw, errDraw = pcall(drawHudContents, sim, player, cardW, cardH, cardY)
    ui.endTransparentWindow()
    if not okDraw and not drawErrLogged then
        drawErrLogged = true
        if ac and ac.log then
            pcall(ac.log, "CorsaConnect Overtake HUD error: " .. tostring(errDraw))
        end
    end
end

function script.update(dt)
    local okUpd, errUpd = pcall(updateInner, dt)
    if not okUpd and not updateErrLogged then
        updateErrLogged = true
        if ac and ac.log then
            pcall(ac.log, "CorsaConnect Overtake HUD update error: " .. tostring(errUpd))
        end
    end
end

function script.drawUI()
    pcall(drawUIInner)
end
"""


def normalize_hud_style(style: str | None) -> str:
    """Normalize a HUD style key to one of VALID_HUD_STYLES (default 'nohesi')."""
    if isinstance(style, str):
        s = style.strip().lower()
        if s in VALID_HUD_STYLES:
            return s
    return "nohesi"


def render_overtake_lua(
    min_speed_kph: int = 80,
    hud_title: str = "CORSA OVERTAKE",
    show_leaderboard: bool = True,
    style: str = "nohesi",
    penalties_enabled: bool = False,
    session_id: str = "",
    report_url: str = "",
) -> str:
    """Render the self-hosted CSP online Lua overtake/near-miss script."""
    clamped_speed = max(30, min(200, int(min_speed_kph)))
    cleaned_title = re.sub(r'["\\\r\n]+', " ", str(hud_title or "")).strip()
    if not cleaned_title:
        cleaned_title = "CORSA OVERTAKE"
    cleaned_session = re.sub(r"[^a-zA-Z0-9_-]+", "", str(session_id or ""))[:24]
    cleaned_report_url = re.sub(r'["\\\r\n]+', "", str(report_url or "")).strip()
    norm_style = normalize_hud_style(style)
    palette = _STYLE_PALETTES[norm_style]
    return (
        _LUA_TEMPLATE
        .replace("__MIN_SPEED__", str(clamped_speed))
        .replace("__HUD_TITLE__", cleaned_title)
        .replace("__HUD_STYLE__", norm_style)
        .replace("__SHOW_LEADERBOARD__", "true" if show_leaderboard else "false")
        .replace("__PENALTIES_ENABLED__", "true" if penalties_enabled else "false")
        .replace("__SESSION_ID__", cleaned_session)
        .replace("__REPORT_URL__", cleaned_report_url)
        .replace("__THEME_CARD_BG__", palette["cardBg"])
        .replace("__THEME_BORDER__", palette["border"])
        .replace("__THEME_TOP_ACCENT__", palette["topAccent"])
        .replace("__THEME_HEAT_COL__", palette["heatCol"])
        .replace("__THEME_MULT_BG__", palette["multBg"])
        .replace("__THEME_MULT_TEXT__", palette["multText"])
        .replace("__THEME_PILL_BG__", palette["pillBg"])
        .replace("__THEME_PILL_TEXT__", palette["pillText"])
        .replace("__THEME_LIFE_COL__", palette["lifeCol"])
        .replace("__THEME_RANK3_BG__", palette["rank3Bg"])
        .replace("__THEME_RANK3_TEXT__", palette["rank3Text"])
        .replace("__THEME_LABEL_COL__", palette["labelCol"])
        .replace("__THEME_PB_COL__", palette["pbCol"])
    )
