"""Self-hosted CSP online Lua script generator for No Hesi-style overtake/near-miss scoring."""

from __future__ import annotations

import re

_LUA_TEMPLATE = r"""-- CorsaConnect No Hesi / Overtake Points HUD (CSP Online Server Script)
-- Compatible with LuaJIT / Lua 5.1 and CSP 0.1.76+ (tested target: CSP 0.2.11)

local REQUIRED_SPEED = __MIN_SPEED__
local HUD_TITLE = "__HUD_TITLE__"
local COMBO_DURATION = 8.0
local SLOW_GRACE_TIME = 3.0
local PASS_COOLDOWN = 2.5
local POPUP_LIFETIME = 2.2
local MAX_POPUPS = 3
local MAX_COMBO = 25.0

local storage = nil
local pb = 0
local pbDirty = false
local pbSaveTimer = 0.0

do
    if ac and ac.storage then
        local ok, res = pcall(ac.storage, { pb = 0 })
        if ok and res ~= nil then
            storage = res
            local okVal, val = pcall(function() return storage.pb end)
            if okVal and type(val) == "number" and val > 0 then
                pb = math.floor(val)
            end
        end
    end
end

local score = 0.0
local combo = 1.0
local comboTimer = 0.0
local slowTimer = 0.0
local overtakeCount = 0
local nearMissCount = 0
local pitGrace = 1.5
local crashCooldown = 0.0
local flashRed = 0.0
local scorePulse = 0.0
local simTime = 0.0
local carStates = {}
local popups = {}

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

local function flushPB()
    if pbDirty and storage ~= nil then
        pcall(function() storage.pb = math.floor(pb) end)
        pbDirty = false
    end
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
        pbDirty = true
        isNewPB = true
        flushPB()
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
    overtakeCount = 0
    nearMissCount = 0
end

local function comboColor(c)
    if c >= 8.0 then
        return rgbm(1.0, 0.22, 0.58, 1.0)
    elseif c >= 4.0 then
        return rgbm(1.0, 0.82, 0.18, 1.0)
    elseif c >= 2.0 then
        return rgbm(0.18, 0.88, 1.0, 1.0)
    end
    return rgbm(0.95, 0.96, 0.98, 1.0)
end

local function updateInner(dt)
    if not dt or dt <= 0 or dt > 0.5 then
        return
    end
    simTime = simTime + dt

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

    if pbDirty then
        pbSaveTimer = pbSaveTimer + dt
        if pbSaveTimer >= 1.5 then
            pbSaveTimer = 0.0
            flushPB()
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
    if sim.isReplayActive or sim.isInMainMenu or sim.isPaused then
        return
    end

    -- Pit / spawn protection
    if player.isInPit or player.isInPitlane then
        if score > 0 then
            bankScoreAndReset(nil, nil)
        end
        carStates = {}
        pitGrace = 1.5
        return
    end

    local speed = player.speedKmh or 0.0

    -- Collision / crash reset
    local collided = (player.collidedWith ~= nil and player.collidedWith >= 0)
        or (player.collisionDepth ~= nil and player.collisionDepth > 0.02)
    if pitGrace <= 0.0 and crashCooldown <= 0.0 and collided then
        if score > 0 then
            bankScoreAndReset("CRASHED! SCORE RESET", rgbm(1.0, 0.25, 0.25, 1.0))
            flashRed = 1.0
        end
        crashCooldown = 1.5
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
            local whole = math.floor(score)
            if whole > pb then
                pb = whole
                pbDirty = true
            end
        end
    else
        if score > 0.0 then
            slowTimer = slowTimer + dt
            if slowTimer >= SLOW_GRACE_TIME then
                bankScoreAndReset("TOO SLOW! RUN ENDED", rgbm(1.0, 0.68, 0.15, 1.0))
            end
        end
    end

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
                                if whole > pb then
                                    pb = whole
                                    pbDirty = true
                                    flushPB()
                                end

                                local label = isOncoming and ("ONCOMING " .. tier) or tier
                                pushPopup(label .. " +" .. formatNumber(pts), color)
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

local function drawCenteredText(text, fontSize, centerX, y, color)
    local textW = 0
    if ui.measureDWriteText then
        local okM, measured = pcall(ui.measureDWriteText, text, fontSize)
        if okM and measured and measured.x then
            textW = measured.x
        end
    end
    ui.dwriteDrawText(text, fontSize, vec2(centerX - textW * 0.5, y), color)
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

    local winW = 360
    local winH = 240
    local winX = math.floor((screenW - winW) * 0.5)
    local winY = 24

    ui.beginTransparentWindow("corsaConnectOvertakeHUD", vec2(winX, winY), vec2(winW, winH), true)

    local cardX1, cardY1 = 10, 0
    local cardX2, cardY2 = 350, 122
    local cCol = comboColor(combo)

    -- Card background
    local bgCol = rgbm(0.05, 0.06, 0.09, 0.84)
    if flashRed > 0.01 then
        bgCol = rgbm(0.05 + 0.35 * flashRed, 0.06, 0.09, 0.88)
    end
    ui.drawRectFilled(vec2(cardX1, cardY1), vec2(cardX2, cardY2), bgCol, 12)

    -- Card border (red flash on crash, combo tint when active)
    local borderCol = rgbm(1.0, 1.0, 1.0, 0.14)
    if flashRed > 0.01 then
        borderCol = rgbm(1.0, 0.2, 0.2, 0.45 + 0.5 * flashRed)
    elseif comboTimer > 0.0 then
        borderCol = rgbm(cCol.r, cCol.g, cCol.b, 0.45 + 0.35 * scorePulse)
    end
    ui.drawRect(vec2(cardX1, cardY1), vec2(cardX2, cardY2), borderCol, 12, nil, 1.5)

    -- Top header row
    ui.dwriteDrawText(HUD_TITLE, 11, vec2(24, 9), rgbm(0.95, 0.28, 0.28, 0.95))
    local pbText = "PB " .. formatNumber(pb)
    local pbW = 70
    if ui.measureDWriteText then
        local okM, m = pcall(ui.measureDWriteText, pbText, 11)
        if okM and m and m.x then
            pbW = m.x
        end
    end
    ui.dwriteDrawText(pbText, 11, vec2(336 - pbW, 9), rgbm(1.0, 0.84, 0.22, 0.95))

    -- Main score readout
    local scoreText = formatNumber(math.floor(score))
    local scoreColor = scorePulse > 0.05
        and rgbm(1.0, 1.0 - 0.12 * scorePulse, 0.82 + 0.18 * (1.0 - scorePulse), 1.0)
        or rgbm(1.0, 1.0, 1.0, 1.0)
    ui.dwriteDrawText(scoreText, 32, vec2(24, 26), scoreColor)

    local scoreW = 0
    if ui.measureDWriteText then
        local okM, m = pcall(ui.measureDWriteText, scoreText, 32)
        if okM and m and m.x then
            scoreW = m.x
        end
    end
    ui.dwriteDrawText("PTS", 11, vec2(30 + scoreW, 47), rgbm(0.65, 0.68, 0.75, 0.9))

    -- Combo multiplier pill
    local pillX1, pillY1 = 258, 30
    local pillX2, pillY2 = 336, 62
    ui.drawRectFilled(vec2(pillX1, pillY1), vec2(pillX2, pillY2), rgbm(cCol.r, cCol.g, cCol.b, 0.18), 8)
    ui.drawRect(vec2(pillX1, pillY1), vec2(pillX2, pillY2), rgbm(cCol.r, cCol.g, cCol.b, 0.7), 8, nil, 1.2)
    drawCenteredText(string.format("%.1fx", combo), 18, (pillX1 + pillX2) * 0.5, 34, cCol)

    -- Combo decay bar
    local barX1, barY1 = 24, 74
    local barX2, barY2 = 336, 80
    ui.drawRectFilled(vec2(barX1, barY1), vec2(barX2, barY2), rgbm(1.0, 1.0, 1.0, 0.12), 3)
    if comboTimer > 0.0 then
        local ratio = math.max(0.0, math.min(1.0, comboTimer / COMBO_DURATION))
        local fillW = math.floor((barX2 - barX1) * ratio)
        if fillW > 2 then
            ui.drawRectFilled(vec2(barX1, barY1), vec2(barX1 + fillW, barY2), cCol, 3)
        end
    end

    -- Bottom stats strip
    local speed = math.floor((player.speedKmh or 0.0) + 0.5)
    if slowTimer > 0.0 then
        local remain = math.max(0.0, SLOW_GRACE_TIME - slowTimer)
        ui.dwriteDrawText(string.format("SLOW! %.1fs", remain), 12, vec2(24, 92), rgbm(1.0, 0.35, 0.25, 1.0))
    else
        local spdCol = speed >= REQUIRED_SPEED
            and rgbm(0.85, 0.9, 0.96, 0.92)
            or rgbm(0.6, 0.64, 0.7, 0.75)
        ui.dwriteDrawText(string.format("SPEED: %d KM/H", speed), 12, vec2(24, 92), spdCol)
    end
    ui.dwriteDrawText(string.format("PASSES: %d", overtakeCount), 12, vec2(170, 92), rgbm(0.75, 0.8, 0.88, 0.9))
    ui.dwriteDrawText(string.format("NEAR: %d", nearMissCount), 12, vec2(272, 92), rgbm(0.25, 0.92, 1.0, 0.95))

    -- Floating pop-up callout feed below card
    for idx = 1, #popups do
        local p = popups[idx]
        local t = math.max(0.0, math.min(1.0, p.age / POPUP_LIFETIME))
        local alpha = 1.0
        if t > 0.65 then
            alpha = math.max(0.0, 1.0 - (t - 0.65) / 0.35)
        end
        local driftY = (1.0 - t) * 8.0
        local rowY = 132 + (idx - 1) * 30 - driftY
        local textW = 160
        if ui.measureDWriteText then
            local okM, m = pcall(ui.measureDWriteText, p.text, 14)
            if okM and m and m.x then
                textW = m.x
            end
        end
        local halfPill = math.floor(textW * 0.5) + 14
        ui.drawRectFilled(
            vec2(180 - halfPill, rowY - 2),
            vec2(180 + halfPill, rowY + 22),
            rgbm(0.05, 0.06, 0.09, 0.78 * alpha),
            8
        )
        ui.dwriteDrawText(
            p.text,
            14,
            vec2(180 - textW * 0.5, rowY + 1),
            rgbm(p.color.r, p.color.g, p.color.b, alpha)
        )
    end

    ui.endTransparentWindow()
end

function script.update(dt)
    pcall(updateInner, dt)
end

function script.drawUI()
    pcall(drawUIInner)
end
"""


def render_overtake_lua(min_speed_kph: int = 80, hud_title: str = "CORSA OVERTAKE") -> str:
    """Render the self-hosted CSP online Lua overtake/near-miss script."""
    clamped_speed = max(30, min(200, int(min_speed_kph)))
    cleaned_title = re.sub(r'["\\\r\n]+', " ", str(hud_title or "")).strip()
    if not cleaned_title:
        cleaned_title = "CORSA OVERTAKE"
    return (
        _LUA_TEMPLATE
        .replace("__MIN_SPEED__", str(clamped_speed))
        .replace("__HUD_TITLE__", cleaned_title)
    )
