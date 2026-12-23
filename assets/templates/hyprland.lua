-- Only painted parts of these surfaces request compositor blur.
if hl.layer_rule then
    poedeck_dashboard_blur = hl.layer_rule({
        name = "poedeck-dashboard-blur",
        match = {namespace = "^poedeck-dashboard-blur$"},
        blur = true,
        ignore_alpha = 0.02
    })
    poedeck_rail_blur = hl.layer_rule({
        name = "poedeck-rail-blur",
        match = {namespace = "^poedeck-app-rail-blur$"},
        blur = true,
        ignore_alpha = 0.02
    })
end

local function dashboard_disabled()
    local f = io.open(@@DISABLED@@, "r")
    if f then f:close() return true end
    return false
end
-- Keep the normal workspace bindings available when the dashboard is disabled.
local previous_workspace = {}
local pending_return = {}

local authentication_agents = {
    ["hyprpolkitagent"] = true,
    ["org.hyprland.hyprpolkitagent"] = true,
    ["polkit-gnome-authentication-agent-1"] = true,
    ["polkit-kde-authentication-agent-1"] = true,
    ["org.kde.polkit-kde-authentication-agent-1"] = true,
    ["policykit1-kde"] = true,
    ["lxqt-policykit-agent"] = true,
    ["mate-polkit"] = true,
    ["polkit-mate-authentication-agent-1"] = true,
    ["xfce-polkit"] = true,
}

local function is_authentication_window(window)
    return authentication_agents[string.lower(window.class or "")] == true
end

hl.window_rule({
    name = "poedeck-system-updates",
    match = {class = "^dashboard-updates$"},
    float = true,
    center = true,
    size = "800 520"
})

local function protect_home(window, follow_new_window)
    if dashboard_disabled() then return end
    if not window or not window.workspace or is_authentication_window(window)
        or window.class == "dashboard-updates" then return end
    local address = window.address
    if not address then return end
    local workspace = window.workspace
    if workspace.id ~= 1 then
        previous_workspace[address] = workspace.name
        return
    end
    if pending_return[address] then return end
    local destination = previous_workspace[address] or "2"
    -- Defer until Hyprland has completed the original map/move operation.
    pending_return[address] = hl.timer(function()
        pending_return[address] = nil
        local current = hl.get_window("address:" .. address)
        if not dashboard_disabled() and current and current.workspace and current.workspace.id == 1
            and not is_authentication_window(current) and current.class ~= "dashboard-updates" then
            hl.dispatch(hl.dsp.window.move({
                window = current,
                workspace = destination,
                silent = not follow_new_window,
            }))
        end
    end, { timeout = 1, type = "oneshot" })
end

hl.on("window.move_to_workspace", function(window)
    protect_home(window, false)
end)
hl.on("window.open", function(window)
    protect_home(window, true)
end)
hl.on("window.close", function(window)
    if not window or not window.address then return end
    previous_workspace[window.address] = nil
    if pending_return[window.address] then
        pending_return[window.address]:set_enabled(false)
        pending_return[window.address] = nil
    end
end)
-- Seed history after reload and clear any application windows already on home.
for _, window in ipairs(hl.get_windows()) do
    protect_home(window, false)
end
