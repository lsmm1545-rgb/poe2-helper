-- PoE2 Helper bridge: JSON command interface on top of headless Path of Building 2.
local json = require("dkjson")
local t_insert = table.insert

local B = {}
local SETTINGS = { metric = "auto" } -- auto | full | hit

local GEAR_SLOTS = { "Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt" }
local SLOT_KO = {
	["Weapon 1"] = "무기", ["Weapon 2"] = "보조 무기/방패", ["Helmet"] = "투구", ["Body Armour"] = "갑옷",
	["Gloves"] = "장갑", ["Boots"] = "신발", ["Amulet"] = "목걸이", ["Ring 1"] = "반지 1", ["Ring 2"] = "반지 2",
	["Ring 3"] = "반지 3", ["Belt"] = "허리띠",
}

local function frame(n)
	for _ = 1, (n or 1) do runCallback("OnFrame") end
end

local function num(v) return type(v) == "number" and v or 0 end

-- Main damage number the optimiser maximises
local function dpsOf(out)
	if not out then return 0 end
	if SETTINGS.metric == "full" and num(out.FullDPS) > 0 then return out.FullDPS end
	if out.Minion and num(out.Minion.CombinedDPS) > 0 and num(out.CombinedDPS) == 0 then
		return out.Minion.CombinedDPS
	end
	if SETTINGS.metric == "hit" then return num(out.TotalDPS) end
	local v = num(out.CombinedDPS)
	if v == 0 then v = num(out.TotalDPS) end
	if v == 0 and out.Minion then v = num(out.Minion.CombinedDPS) end
	return v
end

local STAT_KEYS = {
	"Life", "EnergyShield", "Mana", "Spirit", "Armour", "Evasion", "TotalEHP",
	"FireResist", "ColdResist", "LightningResist", "ChaosResist",
	"TotalDPS", "CombinedDPS", "FullDPS", "AverageHit", "Speed", "CritChance", "CritMultiplier", "HitChance",
	"BlockChance", "SpellBlockChance", "MovementSpeedMod", "Str", "Dex", "Int",
}

local function snapshot(out)
	local s = { dps = dpsOf(out) }
	for _, k in ipairs(STAT_KEYS) do s[k] = num(out[k]) end
	return s
end

local function delta(base, new)
	local d = {}
	for k, v in pairs(new) do d[k] = v - (base[k] or 0) end
	return d
end

local function mainOut()
	return build.calcsTab.mainOutput
end

local function calculator()
	return build.calcsTab:GetMiscCalculator()
end

local function itemInSlot(slotName)
	local slot = build.itemsTab.slots[slotName]
	if not slot or not slot.selItemId or slot.selItemId == 0 then return nil end
	return build.itemsTab.items[slot.selItemId]
end

local function itemName(item)
	if not item then return nil end
	local n = item.title or item.name or "?"
	if item.baseName and item.title and item.baseName ~= item.title then n = item.title .. " (" .. item.baseName .. ")" end
	return n
end

---------------------------------------------------------------------------
-- Loading
---------------------------------------------------------------------------
local function decodeCode(code)
	code = code:gsub("%s+", "")
	if code:match("^<%?xml") or code:match("^<PathOfBuilding") then return code end
	local b64 = code:gsub("-", "+"):gsub("_", "/")
	local raw = common.base64.decode(b64)
	local xmlText = raw and Inflate(raw)
	if not xmlText or #xmlText == 0 then error("빌드 코드를 해석할 수 없습니다. PoB2의 Export 코드인지 확인해 주세요.") end
	return xmlText
end

function B.load(req)
	local xmlText = decodeCode(req.code)
	__mainObject__.main:SetMode("BUILD", false, req.name or "Imported", xmlText)
	frame(2)
	build = __mainObject__.main.modes["BUILD"]
	return B.summary()
end

function B.new_build(req)
	__mainObject__.main:SetMode("BUILD", false, "New")
	frame(2)
	build = __mainObject__.main.modes["BUILD"]
	return B.summary()
end

function B.export(req)
	local xmlText = build:SaveDB("code")
	local code = common.base64.encode(Deflate(xmlText)):gsub("+", "-"):gsub("/", "_")
	return { code = code }
end

function B.settings(req)
	if req.metric then SETTINGS.metric = req.metric end
	return SETTINGS
end

---------------------------------------------------------------------------
-- Summary
---------------------------------------------------------------------------
local function groupInfo(i, g)
	local names = {}
	for _, s in ipairs(g.displaySkillList or {}) do
		t_insert(names, s.activeEffect and s.activeEffect.grantedEffect and s.activeEffect.grantedEffect.name or "?")
	end
	local supports = {}
	for _, gem in ipairs(g.gemList or {}) do
		if gem.gemData and gem.gemData.grantedEffect and gem.gemData.grantedEffect.support then
			t_insert(supports, { name = gem.gemData.name, enabled = gem.enabled ~= false, level = gem.level })
		end
	end
	return {
		index = i, label = g.label ~= "" and g.label or nil, enabled = g.enabled ~= false,
		skills = names, supports = supports, slot = g.slot, source = g.source and true or nil,
	}
end

function B.summary()
	local out = mainOut()
	local groups = {}
	for i, g in ipairs(build.skillsTab.socketGroupList) do
		if g.displaySkillList and #g.displaySkillList > 0 then
			t_insert(groups, groupInfo(i, g))
		end
	end
	local items = {}
	for _, slotName in ipairs(GEAR_SLOTS) do
		local it = itemInSlot(slotName)
		t_insert(items, { slot = slotName, slotKo = SLOT_KO[slotName], name = itemName(it), rarity = it and it.rarity })
	end
	local mainSkillName
	local mg = build.skillsTab.socketGroupList[build.mainSocketGroup]
	if mg and mg.displaySkillList and mg.displaySkillList[mg.mainActiveSkill or 1] then
		local s = mg.displaySkillList[mg.mainActiveSkill or 1]
		mainSkillName = s.activeEffect.grantedEffect.name
	end
	return {
		className = build.spec.curClassName, ascendancy = build.spec.curAscendClassName,
		level = build.characterLevel, mainGroup = build.mainSocketGroup, mainSkill = mainSkillName,
		groups = groups, items = items, stats = snapshot(out), metric = SETTINGS.metric,
		pointsUsed = build.spec:CountAllocNodes(),
	}
end

-- Season start: an empty build of the given class at the given level (gear is added afterwards)
function B.start_fresh(req)
	__mainObject__.main:SetMode("BUILD", false, "New")
	frame(2)
	build = __mainObject__.main.modes["BUILD"]
	local classId = build.spec.tree.classNameMap[req.className or ""]
	if classId then
		build.spec:SelectClass(classId)
		build.spec:AddUndoState()
	end
	build.characterLevel = math.max(1, math.min(100, tonumber(req.level) or 1))
	build.characterLevelAutoMode = false
	build.buildFlag = true
	frame(2)
	return B.summary()
end

function B.set_class(req)
	local classId = build.spec.tree.classNameMap[req.className or ""]
	if not classId then error("직업을 찾을 수 없습니다: " .. tostring(req.className)) end
	build.spec:SelectClass(classId)
	build.spec:AddUndoState()
	build.buildFlag = true
	frame(2)
	return B.summary()
end

function B.class_list()
	local list = {}
	-- classes of the newest passive tree: a build made on an older tree does not know the newer classes
	local tree = build.spec.tree
	if latestTreeVersion and build.spec.treeVersion ~= latestTreeVersion then
		local ok, t = pcall(function() return __mainObject__.main:LoadTree(latestTreeVersion) end)
		if ok and t and t.classNameMap then tree = t end
	end
	for name in pairs(tree.classNameMap) do t_insert(list, name) end
	table.sort(list)
	return list
end

function B.set_main(req)
	build.mainSocketGroup = req.group
	local g = build.skillsTab.socketGroupList[req.group]
	if g and req.skill then g.mainActiveSkill = req.skill end
	build.buildFlag = true
	frame(2)
	return B.summary()
end

function B.set_level(req)
	build.characterLevel = math.max(1, math.min(100, tonumber(req.level) or build.characterLevel))
	build.characterLevelAutoMode = false
	build.buildFlag = true
	frame(2)
	return B.summary()
end

---------------------------------------------------------------------------
-- Item comparison
---------------------------------------------------------------------------
-- PoB changed how objects are built (old: new("Item", raw); newer: new("Item"):Item(raw)); work with both.
local function newItem(raw)
	local ok, item = pcall(new, "Item", raw)
	if ok then return item end
	return new("Item"):Item(raw)
end

-- Base files PoB2 ships but does not load yet (1.0 trap tools: "Clay Trap", "Urn Trap", ...). Loaded once here the
-- way Modules/Data.lua loads the others, so items on those bases can be read (pob2/ itself is not changed).
local EXTRA_BASES = { "traptool" }
local extraBasesDone = false
local function loadExtraBases()
	if extraBasesDone then return end
	extraBasesDone = true
	for _, file in ipairs(EXTRA_BASES) do
		local ok, loader = pcall(LoadModule, "Data/Bases/" .. file)
		if ok and type(loader) == "function" then
			local added = { }
			pcall(loader, added)
			for id, base in pairs(added) do
				if not data.itemBases[id] then
					data.itemBases[id] = base
					base.id = id
					base.implicitLines = { }
					for line in (base.implicit or ""):gmatch("[^\n]+") do
						table.insert(base.implicitLines, line)
					end
					data.itemBasesByName[base.name] = data.itemBasesByName[base.name] or { }
					table.insert(data.itemBasesByName[base.name], base)
					local t = base.type .. (base.subType and (": " .. base.subType) or "")
					data.itemBaseLists[t] = data.itemBaseLists[t] or { }
					table.insert(data.itemBaseLists[t], { label = base.name, name = base.name, id = id, base = base })
				end
			end
		end
	end
end

local function parseItem(text)
	loadExtraBases()
	text = text:gsub("\r\n", "\n")
	local ok, item = pcall(function() return newItem(text) end)
	if not ok or not item or not item.base then
		error("아이템을 해석하지 못했습니다. 게임에서 Ctrl+C(영문 클라이언트) 또는 Ctrl+Alt+C로 복사한 텍스트를 붙여넣어 주세요.")
	end
	item:NormaliseQuality()
	item:BuildModList()
	return item
end

function B.compare_item(req)
	local item = parseItem(req.text)
	local calcFunc, baseOut = calculator()
	local base = snapshot(baseOut)
	local results = {}
	for _, slotName in ipairs({ "Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Ring 3", "Belt" }) do
		local slot = build.itemsTab.slots[slotName]
		if slot and build.itemsTab:IsItemValidForSlot(item, slotName) and (slotName ~= "Ring 3" or itemInSlot(slotName)) then
			local out = calcFunc({ repSlotName = slotName, repItem = item })
			local cur = itemInSlot(slotName)
			t_insert(results, {
				slot = slotName, slotKo = SLOT_KO[slotName], current = itemName(cur),
				new = snapshot(out), delta = delta(base, snapshot(out)),
			})
		end
	end
	if #results == 0 then error("이 아이템을 착용할 수 있는 부위를 찾지 못했습니다 (" .. (item.base.type or "?") .. ").") end
	return { item = itemName(item), base = base, results = results }
end

function B.equip_item(req)
	local item = parseItem(req.text)
	build.itemsTab:AddItem(item, true)
	local slot = build.itemsTab.slots[req.slot]
	slot:SetSelItemId(item.id)
	build.itemsTab:PopulateSlots()
	build.buildFlag = true
	frame(2)
	return B.summary()
end

-- The items in the build's gear slots, with their mod lines (the guide page sets them beside the guide's picks)
function B.worn_items()
	loadExtraBases()
	local out = { }
	for _, slotName in ipairs({ "Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt", "Flask 1", "Flask 2" }) do
		local it = itemInSlot(slotName)
		if it then
			local lines = { }
			for _, kind in ipairs({ "enchantModLines", "runeModLines", "implicitModLines", "explicitModLines", "crucibleModLines" }) do
				for _, l in ipairs(it[kind] or { }) do
					if l.line and l.line ~= "" then t_insert(lines, l.line) end
				end
			end
			t_insert(out, {
				slot = slotName, title = it.title or it.name, base = it.baseName or (it.base and it.base.name), rarity = it.rarity,
				type = it.base and it.base.type, ilvl = it.itemLevel, req = it.requirements and it.requirements.level or 0,
				lines = lines,
			})
		end
	end
	return out
end

---------------------------------------------------------------------------
-- Affix value per slot ("what should I look for on this slot?")
---------------------------------------------------------------------------
local function bestAffixesFor(item, ilvl)
	local pool = item.affixes or data.itemMods.Item
	local groups = {}
	for modId, mod in pairs(pool) do
		if (mod.type == "Prefix" or mod.type == "Suffix") and (mod.level or 1) <= ilvl and item:GetModSpawnWeight(mod) > 0 then
			local key = (mod.group or modId) .. "|" .. mod.type
			local prev = groups[key]
			if not prev or (mod.level or 1) > (prev.level or 1) then
				groups[key] = { id = modId, mod = mod, level = mod.level or 1 }
			end
		end
	end
	local list = {}
	for _, g in pairs(groups) do t_insert(list, g) end
	return list
end

function B.affix_values(req)
	local slotName = req.slot
	local ilvl = tonumber(req.ilvl) or 82
	local roll = tonumber(req.roll) or 1.0
	local cur = itemInSlot(slotName)
	if not cur then error("이 부위(" .. (SLOT_KO[slotName] or slotName) .. ")에 장착된 아이템이 없습니다. 먼저 PoB2에서 베이스 아이템을 넣어 주세요.") end
	local calcFunc, baseOut = calculator()
	local base = snapshot(baseOut)
	local fast = { requirementsItems = true, requirementsGems = true, nodeAlloc = true }
	local baseRaw = cur:BuildRaw()
	local results = {}
	for _, g in ipairs(bestAffixesFor(cur, ilvl)) do
		local lines = {}
		for i = 1, #g.mod do
			t_insert(lines, itemLib.applyRange(g.mod[i], roll, 1))
		end
		local ok, test = pcall(function() return newItem(baseRaw) end)
		if ok and test then
			for _, l in ipairs(lines) do t_insert(test.explicitModLines, { line = l }) end
			test.rarity = (test.rarity == "UNIQUE" or test.rarity == "RELIC") and test.rarity or "RARE"
			local ok2 = pcall(function() test:BuildAndParseRaw() end)
			if ok2 then
				local out = calcFunc({ repSlotName = slotName, repItem = test })
				local snap = snapshot(out)
				local d = delta(base, snap)
				t_insert(results, {
					lines = lines, type = g.mod.type, affix = g.mod.affix, group = g.mod.group, level = g.level,
					tags = g.mod.modTags, delta = d,
				})
			end
		end
	end
	table.sort(results, function(a, b) return (a.delta.dps or 0) > (b.delta.dps or 0) end)
	return { slot = slotName, slotKo = SLOT_KO[slotName], item = itemName(cur), base = base, results = results, ilvl = ilvl }
end

-- Which slot upgrades give the most: for each slot, sum of the best prefix + suffix values
function B.slot_overview(req)
	local res = {}
	for _, slotName in ipairs(GEAR_SLOTS) do
		if itemInSlot(slotName) then
			local ok, r = pcall(B.affix_values, { slot = slotName, ilvl = req.ilvl, roll = req.roll })
			if ok then
				local top, topDef = {}, {}
				for i = 1, math.min(3, #r.results) do
					if (r.results[i].delta.dps or 0) > 0 then t_insert(top, r.results[i]) end
				end
				local byDef = {}
				for _, x in ipairs(r.results) do t_insert(byDef, x) end
				table.sort(byDef, function(a, b) return (a.delta.TotalEHP or 0) > (b.delta.TotalEHP or 0) end)
				for i = 1, math.min(3, #byDef) do t_insert(topDef, byDef[i]) end
				t_insert(res, { slot = slotName, slotKo = SLOT_KO[slotName], item = r.item, top = top, topDef = topDef, base = r.base })
			end
		end
	end
	return res
end

---------------------------------------------------------------------------
-- Support gem optimiser
---------------------------------------------------------------------------
local function familyOf(nameOrGem)
	if type(nameOrGem) == "table" then
		return nameOrGem.gemFamily or (nameOrGem.name:gsub("%s+[IVX]+$", ""))
	end
	return (nameOrGem:gsub("%s+[IVX]+$", ""))
end

local function supportCandidates(group, includeLineage, maxTier)
	local active = group.displaySkillList and group.displaySkillList[group.mainActiveSkill or 1]
	if not active then error("이 스킬 그룹에서 액티브 스킬을 찾지 못했습니다.") end
	local list = {}
	for gemId, gemData in pairs(build.data.gems) do
		local ge = gemData.grantedEffect
		if ge and ge.support and not gemData.name:match("^Vaal ") and (includeLineage or not (gemData.tags and gemData.tags.lineage))
			and (not maxTier or (gemData.Tier or 1) <= maxTier) and calcLib.canGrantedEffectSupportActiveSkill(ge, active) then
			t_insert(list, gemData)
		end
	end
	return list
end

local function evalGemList(group, calcFunc)
	local out = calcFunc(nil, SETTINGS.metric == "full", { nodeAlloc = true, requirementsItems = true, requirementsGems = true, skipEHP = true, fullDPSOnly = SETTINGS.metric == "full" })
	return dpsOf(out)
end

local function makeGem(gemData)
	return {
		level = build.skillsTab:ProcessGemLevel(gemData), quality = 0, count = 1, enabled = true,
		enableGlobal1 = true, enableGlobal2 = true, gemId = gemData.id, nameSpec = gemData.name,
		skillId = gemData.grantedEffectId, gemData = gemData,
	}
end

function B.support_optimize(req)
	local gi = req.group or build.mainSocketGroup
	local group = build.skillsTab.socketGroupList[gi]
	if not group then error("스킬 그룹을 찾지 못했습니다.") end
	local slots = tonumber(req.slots) or 5
	local prevMain = build.mainSocketGroup
	build.mainSocketGroup = gi
	build.buildFlag = true
	frame(1)

	local calcFunc, baseOut = calculator()
	local baseDPS = dpsOf(baseOut)
	local originalList = group.gemList
	local candidates = supportCandidates(group, req.lineage, tonumber(req.maxTier))

	-- split active gems and current supports
	local actives, currentSupports = {}, {}
	for _, gem in ipairs(originalList) do
		if gem.gemData and gem.gemData.grantedEffect and gem.gemData.grantedEffect.support then
			t_insert(currentSupports, gem)
		else
			t_insert(actives, gem)
		end
	end

	local function withList(supportList)
		local l = {}
		for _, g in ipairs(actives) do t_insert(l, g) end
		for _, g in ipairs(supportList) do t_insert(l, g) end
		group.gemList = l
		local v = evalGemList(group, calcFunc)
		group.gemList = originalList
		return v
	end

	local ok, result = pcall(function()
		-- 1) value of each current support (DPS lost when removed)
		local currentValue = {}
		for i, gem in ipairs(currentSupports) do
			local rest = {}
			for j, g in ipairs(currentSupports) do if j ~= i then t_insert(rest, g) end end
			local v = withList(rest)
			t_insert(currentValue, { name = gem.gemData.name, loss = baseDPS - v, pct = baseDPS > 0 and (baseDPS - v) / baseDPS * 100 or 0 })
		end

		-- 2) greedy build of best set from scratch
		local nakedDPS = withList({})
		local chosen, chosenGems, usedFamily = {}, {}, {}
		local pool = candidates
		local firstRound
		local cur = nakedDPS
		for round = 1, slots do
			local best, bestV, scores = nil, cur, {}
			for _, gd in ipairs(pool) do
				if not usedFamily[familyOf(gd)] then
					local trial = {}
					for _, g in ipairs(chosenGems) do t_insert(trial, g) end
					t_insert(trial, makeGem(gd))
					local v = withList(trial)
					t_insert(scores, { gd = gd, v = v })
					if v > bestV then best, bestV = gd, v end
				end
			end
			if round == 1 then
				table.sort(scores, function(a, b) return a.v > b.v end)
				firstRound = scores
				-- prune pool to promising candidates for later rounds
				pool = {}
				for i = 1, math.min(#scores, 45) do t_insert(pool, scores[i].gd) end
			end
			if not best then break end
			t_insert(chosen, { name = best.name, dps = bestV, gain = bestV - cur })
			t_insert(chosenGems, makeGem(best))
			usedFamily[familyOf(best)] = true
			cur = bestV
		end

		-- 3) one refinement pass: try swapping each chosen support with others in pool
		local improved = true
		local passes = 0
		while improved and passes < 2 do
			improved, passes = false, passes + 1
			for i = 1, #chosenGems do
				for _, gd in ipairs(pool) do
					local fam = familyOf(gd)
					if not usedFamily[fam] then
						local trial = {}
						for j, g in ipairs(chosenGems) do t_insert(trial, j == i and makeGem(gd) or g) end
						local v = withList(trial)
						if v > cur * 1.0001 then
							usedFamily[familyOf(chosenGems[i].gemData)] = nil
							usedFamily[fam] = true
							chosenGems[i] = makeGem(gd)
							chosen[i] = { name = gd.name, dps = v, gain = 0 }
							cur = v
							improved = true
						end
					end
				end
			end
		end
		-- recompute marginal gains in final set
		for i, c in ipairs(chosen) do
			local rest = {}
			for j, g in ipairs(chosenGems) do if j ~= i then t_insert(rest, g) end end
			c.gain = cur - withList(rest)
		end

		-- single best additions to the current setup (if a socket is free)
		local singles = {}
		for i = 1, math.min(#firstRound, 15) do
			local gd = firstRound[i].gd
			local trial = {}
			for _, g in ipairs(currentSupports) do t_insert(trial, g) end
			t_insert(trial, makeGem(gd))
			local v = withList(trial)
			t_insert(singles, { name = gd.name, gain = v - baseDPS })
		end
		table.sort(singles, function(a, b) return a.gain > b.gain end)

		local ranking = {}
		for i = 1, math.min(#firstRound, 25) do
			t_insert(ranking, { name = firstRound[i].gd.name, alone = firstRound[i].v - nakedDPS })
		end
		return {
			group = gi, skill = groupInfo(gi, group).skills[1], baseDPS = baseDPS, nakedDPS = nakedDPS,
			optimalDPS = cur, optimal = chosen, current = currentValue, addOne = singles, ranking = ranking,
			candidates = #candidates, slots = slots,
		}
	end)
	group.gemList = originalList
	build.mainSocketGroup = prevMain
	build.buildFlag = true
	frame(1)
	if not ok then error(result) end
	return result
end

function B.apply_supports(req)
	local group = build.skillsTab.socketGroupList[req.group]
	local l = {}
	for _, gem in ipairs(group.gemList) do
		if not (gem.gemData and gem.gemData.grantedEffect and gem.gemData.grantedEffect.support) then t_insert(l, gem) end
	end
	for _, name in ipairs(req.names) do
		for _, gd in pairs(build.data.gems) do
			if gd.name == name then t_insert(l, makeGem(gd)) break end
		end
	end
	group.gemList = l
	build.skillsTab:ProcessSocketGroup(group)
	build.buildFlag = true
	frame(2)
	return B.summary()
end

---------------------------------------------------------------------------
-- Skill comparison: which active skill gem gives most DPS with this gear
---------------------------------------------------------------------------
function B.list_skills(req)
	local list = {}
	for _, gd in pairs(build.data.gems) do
		local ge = gd.grantedEffect
		if ge and not ge.support and gd.tags and gd.tags.grants_active_skill and not gd.name:match("^Vaal ") then
			t_insert(list, { name = gd.name, tags = gd.tagString, weapon = gd.weaponRequirements })
		end
	end
	table.sort(list, function(a, b) return a.name < b.name end)
	return list
end

function B.add_skill(req)
	build.skillsTab:PasteSocketGroup(req.text)
	build.mainSocketGroup = #build.skillsTab.socketGroupList
	build.buildFlag = true
	frame(2)
	return B.summary()
end


---------------------------------------------------------------------------
-- Skill ranking: try every active skill with the current gear/tree
---------------------------------------------------------------------------
local function evalTempGroup(gemData, supportsFn)
	local list = build.skillsTab.socketGroupList
	local group = { label = "", enabled = true, gemList = { makeGem(gemData) }, mainActiveSkill = 1, mainActiveSkillCalcs = 1 }
	t_insert(list, group)
	local idx = #list
	local ok, res = pcall(function()
		build.skillsTab:ProcessSocketGroup(group)
		return supportsFn(idx, group)
	end)
	table.remove(list, idx)
	if not ok then return nil, res end
	return res
end

function B.skill_ranking(req)
	local top = tonumber(req.top) or 6
	local slots = tonumber(req.slots) or 5
	local calcFunc = calculator()
	local rows = {}
	local prevMain = build.mainSocketGroup
	for _, gd in pairs(build.data.gems) do
		local ge = gd.grantedEffect
		local tg = gd.tags or {}
		local kind = req.kind or "fit"
		local kindOk = (kind == "all")
			or (kind == "attack" and tg.attack)
			or (kind == "spell" and tg.spell and not tg.minion)
			or (kind == "minion" and tg.minion)
			or (kind == "fit" and not tg.minion)
		local special = tg.detonator or tg.payoff or tg.trigger or tg.conditional
		if ge and not ge.support and tg.grants_active_skill and not gd.name:match("^Vaal ") and kindOk
			and (kind == "all" or ((gd.Tier or 0) >= 1 and not special))
			and not (tg.meta or tg.buff or tg.aura or tg.persistent or tg.mark or tg.curse or tg.warcry) then
			local v = evalTempGroup(gd, function(idx)
				local ok, out = pcall(calcFunc, { mainSocketGroup = idx })
				if ok and out then return dpsOf(out) end
				return 0
			end)
			if v and v > 0 and v == v and v < math.huge then
				t_insert(rows, { name = gd.name, tags = gd.tagString, weapon = gd.weaponRequirements, raw = v, id = gd.id, tier = gd.Tier })
			end
		end
	end
	table.sort(rows, function(a, b) return a.raw > b.raw end)
	-- optimise supports for the best few to get a realistic comparison
	for i = 1, math.min(top, #rows) do
		local gd = build.data.gems[rows[i].id]
		local r = evalTempGroup(gd, function(idx)
			build.buildFlag = true
			frame(1)
			local ok, res = pcall(B.support_optimize, { group = idx, slots = slots, lineage = req.lineage })
			if ok then return res end
			return nil
		end)
		if r then
			rows[i].optimized = r.optimalDPS
			rows[i].supports = {}
			for _, c in ipairs(r.optimal) do t_insert(rows[i].supports, c.name) end
		end
	end
	build.mainSocketGroup = prevMain
	build.buildFlag = true
	frame(1)
	local limited = {}
	for i = 1, math.min(#rows, tonumber(req.limit) or 40) do t_insert(limited, rows[i]) end
	table.sort(limited, function(a, b) return (a.optimized or a.raw) > (b.optimized or b.raw) end)
	return { results = limited, tested = #rows }
end

function B.use_skill(req)
	local gd
	for _, g in pairs(build.data.gems) do if g.name == req.name and not g.grantedEffect.support then gd = g break end end
	if not gd then error("스킬을 찾을 수 없습니다: " .. tostring(req.name)) end
	local gems = { makeGem(gd) }
	for _, n in ipairs(req.supports or {}) do
		for _, g in pairs(build.data.gems) do if g.name == n and g.grantedEffect.support then t_insert(gems, makeGem(g)) break end end
	end
	local group = { label = "", enabled = true, gemList = gems, mainActiveSkill = 1, mainActiveSkillCalcs = 1 }
	t_insert(build.skillsTab.socketGroupList, group)
	build.skillsTab:ProcessSocketGroup(group)
	build.mainSocketGroup = #build.skillsTab.socketGroupList
	build.buildFlag = true
	frame(2)
	return B.summary()
end

---------------------------------------------------------------------------
-- Build health check (things that commonly get characters killed)
---------------------------------------------------------------------------
function B.health_check(req)
	local o = mainOut()
	local lvl = build.characterLevel or 1
	local issues = {}
	local function add(sev, msg) t_insert(issues, { sev = sev, msg = msg }) end
	for _, r in ipairs({ { "FireResist", "화염" }, { "ColdResist", "냉기" }, { "LightningResist", "번개" } }) do
		local v = num(o[r[1]])
		if v < 75 then add(v < 40 and "high" or "mid", ("%s 저항이 %d%%입니다 (최대 75%% 권장)"):format(r[2], v)) end
	end
	local chaos = num(o.ChaosResist)
	if chaos < 0 and lvl >= 60 then add("low", ("카오스 저항이 %d%%입니다. 후반 맵핑에선 0%% 이상을 목표로 하세요"):format(chaos)) end
	local pool = num(o.Life) + num(o.EnergyShield)
	local target = lvl >= 80 and 3500 or (lvl >= 60 and 2200 or lvl * 25)
	if pool < target then add("mid", ("생명력+에너지 보호막 합계가 %d입니다 (레벨 %d 기준 약 %d 이상 권장)"):format(pool, lvl, target)) end
	if num(o.HitChance) > 0 and num(o.HitChance) < 90 then add("mid", ("명중률이 %d%%입니다. 정확도를 올리면 DPS가 바로 늘어납니다"):format(o.HitChance)) end
	if num(o.MovementSpeedMod) > 0 and num(o.MovementSpeedMod) < 1.2 and lvl >= 40 then add("low", "이동 속도 증가가 낮습니다. 신발에 이동 속도 옵션을 챙기세요") end
	local unused = build.calcsTab.mainEnv and build.calcsTab.mainEnv.player and build.calcsTab.mainEnv.player.output
	if num(o.Str) < 0 then add("high", "힘이 부족합니다") end
	if #issues == 0 then add("ok", "큰 문제는 보이지 않습니다") end
	return issues
end

---------------------------------------------------------------------------
-- Passive tree recommendations
---------------------------------------------------------------------------
function B.passive_recs(req)
	local maxDist = tonumber(req.maxDist) or 6
	local spec = build.spec
	local calcFunc, baseOut = calculator()
	local base = snapshot(baseOut)
	local fast = { requirementsItems = true, requirementsGems = true }
	local results = {}
	for id, node in pairs(spec.nodes) do
		if not node.alloc and node.path and #node.path > 0 and node.pathDist and node.pathDist <= maxDist
			and not node.ascendancyName and node.type ~= "ClassStart" and node.type ~= "AscendClassStart"
			and (node.type == "Notable" or node.type == "Keystone" or (node.type == "Normal" and node.pathDist == 1)) then
			local add = {}
			for _, n in ipairs(node.path) do add[n] = true end
			local ok, out = pcall(calcFunc, { addNodes = add })
			if ok and out then
				local snap = snapshot(out)
				local d = delta(base, snap)
				local stats = {}
				for _, s in ipairs(node.sd or {}) do t_insert(stats, s) end
				t_insert(results, {
					id = id, name = node.dn, type = node.type, cost = node.pathDist, stats = stats, delta = d,
					perPoint = { dps = d.dps / node.pathDist, life = d.Life / node.pathDist, ehp = d.TotalEHP / node.pathDist },
				})
			end
		end
	end
	table.sort(results, function(a, b) return a.perPoint.dps > b.perPoint.dps end)
	local top = {}
	for i = 1, math.min(#results, tonumber(req.limit) or 60) do t_insert(top, results[i]) end
	return { base = base, results = top, considered = #results }
end

-- The game log names each passive the player takes ("projectiles15"); the tree data carries the same ids.
function B.sync_passives(req)
	local want, drop = {}, {}
	for _, s in ipairs(req.ids or {}) do want[s] = true end
	for _, s in ipairs(req.drop or {}) do if not want[s] then drop[s] = true end end
	local added, removed = 0, 0
	for id, node in pairs(build.spec.nodes) do
		local src = build.spec.tree.nodes[id]
		local sid = node.stringId or (src and src.stringId)
		if sid and want[sid] and not node.alloc then
			build.spec:AllocNode(node)
			added = added + 1
		elseif sid and drop[sid] and node.alloc then     -- refunded in game
			build.spec:DeallocNode(node)
			removed = removed + 1
		end
	end
	if added > 0 or removed > 0 then
		build.spec:AddUndoState()
		build.buildFlag = true
		frame(2)
	end
	return { added = added, removed = removed }
end

-- Where a node sits: the already-taken nodes it hangs off and the direction from them (tree coordinates,
-- y grows downwards like on screen), so the player can tell which of several same-named nodes is meant.
function B.node_where(req)
	local n = build.spec.nodes[tonumber(req.id)]
	if not n then error("노드를 찾지 못했습니다") end
	local from = {}
	for _, l in ipairs(n.linked or {}) do
		if l.alloc and l.x and n.x then
			local src = build.spec.tree.nodes[l.id]
			t_insert(from, { id = l.id, sid = l.stringId or (src and src.stringId), name = l.dn,
				dx = n.x - l.x, dy = n.y - l.y, start = (l.type == "ClassStart") or nil })
		end
	end
	return { id = n.id, name = n.dn, from = from }
end

function B.alloc_node(req)
	local node = build.spec.nodes[tonumber(req.id)]
	if not node then error("노드를 찾을 수 없습니다.") end
	build.spec:AllocNode(node)
	build.spec:AddUndoState()
	build.buildFlag = true
	frame(2)
	return B.summary()
end

---------------------------------------------------------------------------
-- Passive tree optimiser + leveling plan
---------------------------------------------------------------------------
-- Score = weighted log of DPS and EHP (so "+10% DPS" is worth the same at any DPS level),
-- minus a penalty for unmet attribute requirements (gems/gear you could not actually use).
local GOALS = {
	balanced = { dps = 0.6, ehp = 0.4 },
	dps = { dps = 1.0, ehp = 0.15 },
	defense = { dps = 0.25, ehp = 1.0 },
}
local ATTRS = { "Str", "Dex", "Int" }
local ATTR_KO = { Str = "힘", Dex = "민첩", Int = "지능" }
local ATTR_PENALTY = 0.02 -- score lost per missing attribute point
local NOTABLE_RADIUS = 10 -- how far (in points) to look for notables/keystones each step
local TREE = { undo = nil }
-- attrScale < 1 while planning the leveling order: gem requirements grow with gem level,
-- which follows character level, so early on only part of the final requirement applies.
local SCORE = { attrScale = 1 }

local function attrDeficits(out)
	local d, total = {}, 0
	for _, a in ipairs(ATTRS) do
		d[a] = math.max(0, num(out["Req" .. a]) * SCORE.attrScale - num(out[a]))
		total = total + d[a]
	end
	return d, total
end

-- Survival targets for "balanced"/"defense": capped elemental resists and a life+ES pool that
-- scales with level (same targets as the build health check).
local function poolTarget(lvl)
	return lvl >= 80 and 3500 or (lvl >= 60 and 2200 or lvl * 25)
end

local function treeScore(out, goal)
	local w = GOALS[goal] or GOALS.balanced
	local dps, ehp = dpsOf(out), num(out.TotalEHP)
	local s = w.dps * math.log(1 + math.max(0, dps)) + w.ehp * math.log(1 + math.max(0, ehp))
	local _, deficit = attrDeficits(out)
	s = s - ATTR_PENALTY * deficit
	if goal ~= "dps" then
		local resMissing = 0
		for _, k in ipairs({ "FireResist", "ColdResist", "LightningResist" }) do
			resMissing = resMissing + math.max(0, 75 - num(out[k]))
		end
		local target = poolTarget(build.characterLevel or 1)
		local poolMissing = math.max(0, target - num(out.Life) - num(out.EnergyShield)) / target
		s = s - 0.004 * resMissing - 0.6 * poolMissing
	end
	return s
end

local function treeSnap(out, goal)
	local s = snapshot(out)
	s.score = treeScore(out, goal)
	local d, total = attrDeficits(out)
	s.attrDeficit = total
	return s
end

-- Passive points available at a character level: level-1 plus campaign quest points reached by then.
local function pointsAtLevel(L)
	local qp = 0
	for _, a in ipairs(build.acts or {}) do
		if (a.level or 1) <= L then qp = math.max(qp, a.questPoints or 0) end
	end
	return L - 1 + qp + num(mainOut().ExtraPoints)
end

local function levelForPoints(p)
	for L = 1, 100 do
		if pointsAtLevel(L) >= p then return L end
	end
	return 100
end

-- Nodes of the main tree that cost a point and that the optimiser may pick as a target
local function isTarget(node)
	return node.type ~= "ClassStart" and node.type ~= "AscendClassStart" and node.type ~= "Mastery"
		and node.type ~= "OnlyImage" and node.type ~= "Socket" and not node.ascendancyName
		and not node.isMultipleChoice and not node.isMultipleChoiceOption and node.isFreeAllocate == nil
end

local function isNormalAlloc(node)
	return node.type ~= "ClassStart" and node.type ~= "AscendClassStart" and not node.ascendancyName and node.isFreeAllocate == nil
end

local function usedNormalPoints()
	local n = 0
	for _, node in pairs(build.spec.allocNodes) do
		if isNormalAlloc(node) then n = n + 1 end
	end
	return n
end

local function freshCalculator()
	build.buildFlag = true
	frame(1)
	return calculator()
end

-- calcFunc re-reads spec.allocNodes on every call, so an empty addNodes evaluates the live tree.
local function evalCurrent(calcFunc)
	return calcFunc({ addNodes = {} })
end

-- Pick the attribute (1=Str, 2=Dex, 3=Int) new attribute nodes should take while searching.
local function preferredAttr(out)
	local d = attrDeficits(out)
	local best, bestV = nil, 0
	for i, a in ipairs(ATTRS) do
		if d[a] > bestV then best, bestV = i, d[a] end
	end
	if best then return best end
	best, bestV = 1, -1
	for i, a in ipairs(ATTRS) do
		local r = num(out["Req" .. a])
		if r > bestV then best, bestV = i, r end
	end
	return best
end

-- Make every unallocated attribute node show the given attribute, so the search values them correctly.
local function previewAttributes(index)
	local spec = build.spec
	for id, node in pairs(spec.nodes) do
		if node.isAttribute and not node.alloc and spec.tree.nodes[id] then
			local tmp = copyTableSafe(spec.tree.nodes[id], false, true)
			if tmp.options and tmp.options[index] then
				spec:ReplaceNode(tmp, tmp.options[index])
				spec.tree:ProcessStats(tmp)
				spec:ReplaceNode(node, tmp)
			end
		end
	end
	spec.attributeIndex = index
end

-- After the search, choose Str/Dex/Int for each allocated attribute node by actually computing it.
local function tuneAttributes(goal)
	local spec = build.spec
	local calcFunc = freshCalculator()
	local ids = {}
	for id, node in pairs(spec.allocNodes) do
		if node.isAttribute then t_insert(ids, id) end
	end
	table.sort(ids)
	local chosen = {}
	for _ = 1, 2 do -- two passes: requirements met by one node change the value of the others
		local changed = false
		for _, id in ipairs(ids) do
			local bestI, bestS
			for i = 1, 3 do
				spec:SwitchAttributeNode(id, i)
				spec:ReplaceNode(spec.nodes[id], spec.hashOverrides[id])
				local s = treeScore(evalCurrent(calcFunc), goal)
				if not bestS or s > bestS + 1e-9 then bestI, bestS = i, s end
			end
			spec:SwitchAttributeNode(id, bestI)
			spec:ReplaceNode(spec.nodes[id], spec.hashOverrides[id])
			if chosen[id] ~= bestI then changed = true end
			chosen[id] = bestI
		end
		if not changed then break end
	end
	-- don't save overrides for nodes that are not allocated
	for id in pairs(spec.hashOverrides) do
		if not spec.allocNodes[id] then spec.hashOverrides[id] = nil end
	end
	spec:BuildAllDependsAndPaths()
end

-- Shortest paths from the allocated tree to each node, walking only through `allowed` nodes.
local function restrictedPaths(allowed)
	local spec = build.spec
	local prev, seen, queue, o = {}, {}, {}, 1
	for _, n in pairs(spec.allocNodes) do
		if not n.ascendancyName then seen[n] = true; t_insert(queue, n) end
	end
	while queue[o] do
		local n = queue[o]; o = o + 1
		if n.type ~= "Mastery" then
			for _, m in ipairs(n.linked) do
				if not seen[m] and not m.alloc and allowed[m.id] then
					seen[m] = true; prev[m] = n; t_insert(queue, m)
				end
			end
		end
	end
	return function(node)
		if node.alloc or not seen[node] then return nil end
		local path, c = {}, node
		while c and not c.alloc do t_insert(path, c); c = prev[c] end
		return path
	end
end

-- Greedy allocation by score gained per point spent (path cost included).
-- Lazy evaluation: candidates are re-scored in order of their last known value, which keeps each
-- step to a handful of real calculations; every few steps everything is re-scored from scratch.
local function greedyFill(budget, goal, opts)
	opts = opts or {}
	local spec = build.spec
	local calcFunc = freshCalculator()
	local curOut = evalCurrent(calcFunc)
	local cur = treeScore(curOut, goal)
	local cache, spent, step = {}, 0, 0
	local trace = opts.trace
	local evals = 0
	while spent < budget do
		step = step + 1
		if step % 15 == 0 then cache = {} end
		if opts.levelScale then
			SCORE.attrScale = math.min(1, levelForPoints(spent + 1) / opts.levelScale)
			cur = treeScore(curOut, goal)
		end
		local remaining = budget - spent
		local pathOf = opts.allowed and restrictedPaths(opts.allowed)
		local cands = {}
		for id, node in pairs(spec.nodes) do
			if not node.alloc and isTarget(node) and (not opts.allowed or opts.allowed[id]) then
				local path = pathOf and pathOf(node) or (not pathOf and node.path)
				local dist = path and #path or 0
				if dist > 0 and dist <= remaining then
					local far = (node.type == "Notable" or node.type == "Keystone") and NOTABLE_RADIUS or 2
					if opts.allowed or dist <= far then
						local g = cache[id]
						t_insert(cands, { node = node, path = path, dist = dist, est = g and g / dist or math.huge })
					end
				end
			end
		end
		if #cands == 0 then break end
		table.sort(cands, function(a, b) return a.est > b.est end)
		local best, bestR, fresh = nil, nil, 0
		for _, c in ipairs(cands) do
			if best and fresh >= 8 and c.est <= bestR then break end
			local add = {}
			for _, p in ipairs(c.path) do add[p] = true end
			local ok, out = pcall(calcFunc, { addNodes = add })
			evals = evals + 1
			if ok and out then
				local g = treeScore(out, goal) - cur
				cache[c.node.id] = g
				local r = g / c.dist
				if not best or r > bestR then best, bestR = c, r end
				fresh = fresh + 1
			end
		end
		if not best or (bestR <= 1e-7 and not opts.spendAll) then break end
		spec.attributeIndex = preferredAttr(curOut)
		spec:AllocNode(best.node, opts.allowed and best.path or nil)
		if opts.attrOverrides then
			for _, p in ipairs(best.path) do
				local o = opts.attrOverrides[p.id]
				if o and p.isAttribute then
					spec.hashOverrides[p.id] = o
					spec:ReplaceNode(spec.nodes[p.id], o)
				end
			end
		end
		cache[best.node.id] = nil
		spent = spent + best.dist
		curOut = evalCurrent(calcFunc)
		cur = treeScore(curOut, goal)
		if trace then
			local small = 0
			for _, p in ipairs(best.path) do if p ~= best.node then small = small + 1 end end
			t_insert(trace, {
				id = best.node.id, name = best.node.dn, type = best.node.type, dist = best.dist, small = small,
				spent = spent, ids = (function() local l = {} for _, p in ipairs(best.path) do t_insert(l, p.id) end return l end)(),
				snap = treeSnap(curOut, goal),
			})
		end
	end
	return spent, evals
end

-- Try to escape greedy's short-sightedness: drop a weak branch and refill the freed points.
local function swapPass(goal, maxTries)
	local spec = build.spec
	local improved = 0
	for _ = 1, maxTries do
		local calcFunc = freshCalculator()
		local cur = treeScore(evalCurrent(calcFunc), goal)
		local options = {}
		for _, node in pairs(spec.allocNodes) do
			if isTarget(node) and node.depends and #node.depends > 0 and #node.depends <= 8 then
				local rem = {}
				for _, d in ipairs(node.depends) do rem[d] = true end
				local ok, out = pcall(calcFunc, { removeNodes = rem })
				if ok and out then
					t_insert(options, { node = node, n = #node.depends, loss = (cur - treeScore(out, goal)) / #node.depends })
				end
			end
		end
		table.sort(options, function(a, b) return a.loss < b.loss end)
		local done = false
		for i = 1, math.min(4, #options) do
			local opt = options[i]
			local state = spec:CreateUndoState()
			local overrides = copyTable(spec.hashOverrides, true)
			spec:DeallocNode(opt.node)
			greedyFill(opt.n, goal)
			local after = treeScore(evalCurrent(freshCalculator()), goal)
			if after > cur + 1e-4 then
				improved = improved + 1
				done = true
				break
			end
			spec:RestoreUndoState(state)
			spec.hashOverrides = overrides
			spec:BuildAllDependsAndPaths()
		end
		if not done then break end
	end
	return improved
end

local function clearNormalTree()
	local spec = build.spec
	for id, node in pairs(spec.allocNodes) do
		if isNormalAlloc(node) then
			spec:DeallocSingleNode(node)
			spec.hashOverrides[id] = nil
		end
	end
	spec:BuildAllDependsAndPaths()
end

local function treeSummaryNodes(ids)
	local list = {}
	for _, id in ipairs(ids) do
		local n = build.spec.nodes[id]
		if n and (n.type == "Notable" or n.type == "Keystone") then
			t_insert(list, { id = id, name = n.dn, type = n.type, stats = n.sd })
		end
	end
	table.sort(list, function(a, b) return (a.type == "Keystone" and 0 or 1) < (b.type == "Keystone" and 0 or 1) or ((a.type == b.type) and a.name < b.name) end)
	return list
end

local function allocatedSet()
	local s = {}
	for id, node in pairs(build.spec.allocNodes) do
		if isNormalAlloc(node) then s[id] = true end
	end
	return s
end

-- req.mode: "addon" (spend remaining points) | "respec" (rebuild the whole tree)
-- req.goal: balanced | dps | defense ; req.level: target level (default: build level)
function B.optimize_tree(req)
	local spec = build.spec
	local goal = GOALS[req.goal] and req.goal or "balanced"
	local level = math.max(2, math.min(100, tonumber(req.level) or build.characterLevel or 1))
	local total = pointsAtLevel(level)
	local before = treeSnap(evalCurrent(freshCalculator()), goal)
	local beforeSet = allocatedSet()
	TREE.undo = { state = spec:CreateUndoState(), overrides = copyTable(spec.hashOverrides, true) }
	local prevAllocMode = spec.allocMode
	spec.allocMode = 0
	local t0 = os.clock()
	local ok, err = pcall(function()
		if req.mode == "respec" then clearNormalTree() end
		local budget = total - usedNormalPoints()
		if budget <= 0 then
			error(("레벨 %d에서 쓸 수 있는 패시브 포인트(%d점)를 이미 모두 썼습니다. 레벨을 올리거나 '전체 다시 짜기'를 써 보세요."):format(level, total))
		end
		local out0 = evalCurrent(freshCalculator())
		previewAttributes(preferredAttr(out0))
		greedyFill(budget, goal)
		swapPass(goal, tonumber(req.swaps) or 6)
		tuneAttributes(goal)
	end)
	spec.allocMode = prevAllocMode
	if not ok then
		spec:RestoreUndoState(TREE.undo.state)
		spec.hashOverrides = TREE.undo.overrides
		spec:BuildAllDependsAndPaths()
		TREE.undo = nil
		build.buildFlag = true
		frame(2)
		error(err)
	end
	spec:AddUndoState()
	build.buildFlag = true
	frame(2)
	local after = treeSnap(mainOut(), goal)
	local afterSet = allocatedSet()
	local added, removed = {}, {}
	for id in pairs(afterSet) do if not beforeSet[id] then t_insert(added, id) end end
	for id in pairs(beforeSet) do if not afterSet[id] then t_insert(removed, id) end end
	local d, _ = attrDeficits(mainOut())
	local deficits = {}
	for _, a in ipairs(ATTRS) do if d[a] > 0 then t_insert(deficits, ("%s %d"):format(ATTR_KO[a], d[a])) end end
	return {
		mode = req.mode, goal = goal, level = level, totalPoints = total, used = usedNormalPoints(),
		before = before, after = after, seconds = os.clock() - t0,
		added = treeSummaryNodes(added), removed = treeSummaryNodes(removed),
		addedCount = #added, removedCount = #removed, deficits = deficits,
		summary = B.summary(),
	}
end

function B.tree_undo(req)
	if not TREE.undo then error("되돌릴 최적화 결과가 없습니다.") end
	local spec = build.spec
	spec:RestoreUndoState(TREE.undo.state)
	spec.hashOverrides = TREE.undo.overrides
	spec:BuildAllDependsAndPaths()
	TREE.undo = nil
	build.buildFlag = true
	frame(2)
	return B.summary()
end

-- Leveling plan for the CURRENT tree: in what order to take it, level by level, and whether a
-- temporary "leveling tree" is clearly stronger early on (and when to refund it).
function B.leveling_plan(req)
	local spec = build.spec
	local goal = GOALS[req.goal] and req.goal or "balanced"
	local finalSet = allocatedSet()
	local finalCount = 0
	for _ in pairs(finalSet) do finalCount = finalCount + 1 end
	if finalCount == 0 then error("찍힌 패시브가 없습니다. 먼저 트리를 최적화하거나 PoB2 빌드를 불러와 주세요.") end
	local saved = { state = spec:CreateUndoState(), overrides = copyTable(spec.hashOverrides, true) }
	local finalOverrides = copyTable(spec.hashOverrides, true)
	local prevAllocMode = spec.allocMode
	spec.allocMode = 0
	local t0 = os.clock()
	local finalTrace, freeTrace, startSnap = {}, {}, nil
	local fullLevel = levelForPoints(finalCount)
	local ok, err = pcall(function()
		-- 1) order of the final tree: greedy restricted to its own nodes
		clearNormalTree()
		startSnap = treeSnap(evalCurrent(freshCalculator()), goal)
		-- keep the final tree's attribute choices while ordering it
		local done = 0
		-- a guide's own stages (Act 1, Act 2, ...): the nodes of an earlier stage are taken before those of a later one
		if req.stages then
			local cum = {}
			for si, ids in ipairs(req.stages) do
				local added = 0
				for _, id in ipairs(ids) do
					id = tonumber(id)
					if id and finalSet[id] and not cum[id] then cum[id] = true; added = added + 1 end
				end
				if added > 0 then
					local from = #finalTrace
					local spent = greedyFill(finalCount - done, goal, { allowed = cum, trace = finalTrace, spendAll = true, attrOverrides = finalOverrides, levelScale = fullLevel })
					for i = from + 1, #finalTrace do
						finalTrace[i].spent = finalTrace[i].spent + done
						finalTrace[i].stage = si
					end
					done = done + spent
				end
			end
		end
		if done < finalCount then
			local from = #finalTrace
			greedyFill(finalCount - done, goal, { allowed = finalSet, trace = finalTrace, spendAll = true, attrOverrides = finalOverrides, levelScale = fullLevel })
			for i = from + 1, #finalTrace do finalTrace[i].spent = finalTrace[i].spent + done end
		end
		-- 2) best tree at every point count with no restriction (what a "leveling tree" would look like)
		if not req.stages and not req.fast then
			clearNormalTree()
			previewAttributes(preferredAttr(evalCurrent(freshCalculator())))
			greedyFill(finalCount, goal, { trace = freeTrace, levelScale = fullLevel })
		end
	end)
	SCORE.attrScale = 1
	spec:RestoreUndoState(saved.state)
	spec.hashOverrides = saved.overrides
	spec:BuildAllDependsAndPaths()
	spec.allocMode = prevAllocMode
	build.buildFlag = true
	frame(2)
	if not ok then error(err) end

	local function at(trace, points)
		local s = { spent = 0, snap = startSnap, n = 0 }
		for i, t in ipairs(trace) do
			if t.spent <= points then s = { spent = t.spent, snap = t.snap, n = i } else break end
		end
		return s
	end
	local function idsUpTo(trace, n)
		local set = {}
		for i = 1, n do for _, id in ipairs(trace[i].ids) do set[id] = true end end
		return set
	end

	-- steps of the final tree, each with the level it becomes affordable
	local steps = {}
	for i, t in ipairs(finalTrace) do
		t_insert(steps, {
			n = i, id = t.id, ids = t.ids, name = t.name, type = t.type, small = t.small, dist = t.dist, points = t.spent, stage = t.stage,
			level = levelForPoints(t.spent), dps = t.snap.dps, ehp = t.snap.TotalEHP, life = t.snap.Life,
		})
	end

	-- checkpoints every 5 levels up to the level the full tree needs
	local checkpoints = {}
	local levels = {}
	for L = 5, fullLevel, 5 do t_insert(levels, L) end
	if levels[#levels] ~= fullLevel then t_insert(levels, fullLevel) end
	local maxGap, maxGapIdx = 0, nil
	for i, L in ipairs(levels) do
		local p = math.min(pointsAtLevel(L), finalCount)
		local f, u = at(finalTrace, p), at(freeTrace, p)
		local gap = u.snap.score - f.snap.score
		t_insert(checkpoints, {
			level = L, points = p, final = f.snap, free = u.snap, finalN = f.n, freeN = u.n, gap = gap,
		})
		if gap > maxGap then maxGap, maxGapIdx = gap, i end
	end

	-- Temporary leveling tree: only when it is clearly stronger for a while (score gap ~ 5%+ combined
	-- power), the final order catches up later (so it really is temporary), and the refund is modest.
	local detour, detourNote
	local switchIdx
	if maxGapIdx and maxGap > 0.04 then
		for i = maxGapIdx + 1, #checkpoints do
			if checkpoints[i].gap <= 0.01 then switchIdx = i break end
		end
		if not switchIdx then
			detourNote = "초반에 더 센 다른 경로가 있지만 끝까지 최종 트리를 따라잡지 않아서(사실상 다른 빌드) 임시 트리로 추천하지 않았습니다."
		end
	end
	if switchIdx then
		local startIdx = maxGapIdx
		for i = maxGapIdx, 1, -1 do
			if checkpoints[i].gap > 0.02 then startIdx = i else break end
		end
		local sw = checkpoints[switchIdx]
		-- nodes on the leveling route just before switching that the final tree doesn't use
		local before = checkpoints[math.max(1, switchIdx - 1)]
		local levelingSet = idsUpTo(freeTrace, before.freeN)
		local refund = {}
		for id in pairs(levelingSet) do if not finalSet[id] then t_insert(refund, id) end end
		local tempNotables = {}
		for i = 1, before.freeN do
			local t = freeTrace[i]
			if not finalSet[t.id] then t_insert(tempNotables, { name = t.name, type = t.type, level = levelForPoints(t.spent) }) end
		end
		detour = {
			fromLevel = checkpoints[startIdx].level, untilLevel = sw.level, refundCount = #refund,
			temp = tempNotables, peakLevel = checkpoints[maxGapIdx].level,
			peakDpsPct = (checkpoints[maxGapIdx].free.dps / math.max(1e-9, checkpoints[maxGapIdx].final.dps) - 1) * 100,
			peakEhpPct = (checkpoints[maxGapIdx].free.TotalEHP / math.max(1e-9, checkpoints[maxGapIdx].final.TotalEHP) - 1) * 100,
			route = (function()
				local l = {}
				for i = 1, before.freeN do
					local t = freeTrace[i]
					t_insert(l, { name = t.name, type = t.type, small = t.small, points = t.spent, level = levelForPoints(t.spent), keep = finalSet[t.id] and true or false })
				end
				return l
			end)(),
		}
		if #refund > 25 then
			detourNote = ("레벨 %d~%d 구간에 더 센 임시 경로가 있지만, 나중에 되돌려야 할 노드가 %d개나 돼서 추천하지 않았습니다. 최종 트리 순서대로 찍는 편이 낫습니다.")
				:format(detour.fromLevel, detour.untilLevel, #refund)
			detour = nil
		end
	end
	return {
		goal = goal, finalCount = finalCount, fullLevel = fullLevel, steps = steps, checkpoints = checkpoints,
		detour = detour, detourNote = detourNote, seconds = os.clock() - t0, start = startSnap,
	}
end

---------------------------------------------------------------------------
-- World area info (for the zone overlay; ids come from the game's Client.txt)
---------------------------------------------------------------------------
-- Stats for the one-line stat bar: the loaded build computed at the in-game level (from the log)
-- with exactly the quest rewards this character received. The build itself is left as it was.
-- req.level, req.done = { ["<Area>|<Info>"] = optionText or true }
---------------------------------------------------------------------------
-- Build maker: picks a skill, supports and a passive tree by itself and returns it as a plan.
-- The player's recorded build is left as it was (only the planned skill group is kept, so that
-- item comparisons have a main skill to calculate with).
---------------------------------------------------------------------------
local PLAN_LABEL = "도우미 추천 빌드"

local function planWeaponText(wtype, level)
	local best, bestLv
	for key, base in pairs(build.data.itemBases) do
		local name = base.name or key   -- PoB 0.25+: keyed by metadata id, the display name is in base.name
		if base.type == wtype and base.weapon and not name:match("^%[") then
			local lv = (base.req and base.req.level) or 0
			if lv <= level and (not bestLv or lv > bestLv or (lv == bestLv and name < best)) then best, bestLv = name, lv end
		end
	end
	if not best then return nil end
	return "Rarity: NORMAL\n" .. best .. "\n", best
end

local function tierLevel(gd)
	local lv = gd.grantedEffect and gd.grantedEffect.levels and gd.grantedEffect.levels[math.max(1, (gd.Tier or 1) * 2 - 1)]
	return lv and lv.levelRequirement or 0
end

function B.make_build(req)
	local spec = build.spec
	local level = math.max(10, math.min(100, tonumber(req.level) or 90))
	local goal = GOALS[req.goal] and req.goal or "balanced"
	local slots = tonumber(req.slots) or 4
	local list = build.skillsTab.socketGroupList
	-- drop the group of an earlier plan
	for i = #list, 1, -1 do
		if list[i].label == PLAN_LABEL then
			table.remove(list, i)
			if build.mainSocketGroup >= i then build.mainSocketGroup = math.max(1, build.mainSocketGroup - 1) end
		end
	end
	local saved = {
		state = spec:CreateUndoState(), overrides = copyTable(spec.hashOverrides, true),
		level = build.characterLevel, main = build.mainSocketGroup,
		weapon = build.itemsTab.slots["Weapon 1"].selItemId,
	}
	local tempItem, weaponName
	local res
	local ok, err = pcall(function()
		build.characterLevel = level
		build.characterLevelAutoMode = false
		if req.weapon and req.weapon ~= "" and req.weapon ~= "none" and (req.tempWeapon or (saved.weapon or 0) == 0) then
			local text
			text, weaponName = planWeaponText(req.weapon, level)
			if text then
				tempItem = newItem(text)
				tempItem:NormaliseQuality()
				tempItem:BuildModList()
				build.itemsTab:AddItem(tempItem, true)
				build.itemsTab.slots["Weapon 1"]:SetSelItemId(tempItem.id)
				build.itemsTab:PopulateSlots()
			end
		end
		build.buildFlag = true
		frame(2)
		-- 1) skill
		local kind = req.kind or "attack"
		local rank = B.skill_ranking({ kind = kind, slots = slots, top = req.skill and 0 or 4, lineage = false, limit = 60 })
		local rows = rank.results
		if #rows == 0 then error("이 무기/유형으로 쓸 수 있는 스킬을 찾지 못했습니다. 무기 종류를 바꿔 보세요.") end
		local pick
		if req.skill then
			for _, r in ipairs(rows) do if r.name == req.skill then pick = r break end end
			if not pick then error("이 무기로는 쓸 수 없는 스킬입니다: " .. tostring(req.skill)) end
			local gd = build.data.gems[pick.id]
			local r = evalTempGroup(gd, function(idx)
				build.buildFlag = true
				frame(1)
				return B.support_optimize({ group = idx, slots = slots, lineage = false })
			end)
			if r then
				pick.optimized = r.optimalDPS
				pick.supports = {}
				for _, c in ipairs(r.optimal) do t_insert(pick.supports, c.name) end
			end
		else
			pick = rows[1]
		end
		local candidates, leveling = {}, {}
		for i, r in ipairs(rows) do
			local gd = build.data.gems[r.id]
			r.unlock = gd and tierLevel(gd) or 0
			if i <= 10 then t_insert(candidates, { name = r.name, tags = r.tags, dps = r.optimized or r.raw, optimized = r.optimized and true or false, unlock = r.unlock }) end
		end
		-- strongest skill available at each unlock level (rough: compared at the target level)
		local byRaw = {}
		for _, r in ipairs(rows) do t_insert(byRaw, r) end
		table.sort(byRaw, function(a, b) return a.raw > b.raw end)
		local seen = {}
		for _, r in ipairs(byRaw) do
			local better = false
			for _, l in ipairs(leveling) do if l.unlock <= r.unlock then better = true break end end
			if not better and not seen[r.name] then t_insert(leveling, { name = r.name, unlock = r.unlock }) seen[r.name] = true end
		end
		table.sort(leveling, function(a, b) return a.unlock < b.unlock end)
		-- 2) put the skill in
		B.use_skill({ name = pick.name, supports = pick.supports or {} })
		list[#list].label = PLAN_LABEL
		local supportsInfo = {}
		for _, n in ipairs(pick.supports or {}) do
			for _, g in pairs(build.data.gems) do
				if g.name == n and g.grantedEffect.support then t_insert(supportsInfo, { name = n, unlock = tierLevel(g) }) break end
			end
		end
		-- 3) tree
		local opt = B.optimize_tree({ mode = req.respec and "respec" or "fill", goal = goal, level = level })
		TREE.undo = nil
		-- 4) order
		local plan = B.leveling_plan({ goal = goal })
		local steps = {}
		for _, st in ipairs(plan.steps) do
			local nodes = {}
			for _, id in ipairs(st.ids or {}) do
				local n = spec.nodes[id]
				if n then
					local stats = {}
					for _, sdl in ipairs(n.sd or {}) do t_insert(stats, sdl) end
					t_insert(nodes, { id = id, name = n.dn, type = n.type, stats = stats })
				end
			end
			t_insert(steps, { n = st.n, name = st.name, type = st.type, level = st.level, points = st.points, nodes = nodes, dps = st.dps, ehp = st.ehp, life = st.life })
		end
		local final = {}
		for id in pairs(allocatedSet()) do t_insert(final, id) end
		res = {
			className = spec.curClassName, level = level, goal = goal, kind = kind, weapon = req.weapon, weaponBase = weaponName,
			skill = pick.name, skillTags = pick.tags, skillUnlock = pick.unlock, supports = supportsInfo,
			candidates = candidates, leveling = leveling, steps = steps, final = final,
			stats = opt.after, deficits = opt.deficits, points = opt.used,
			detourNote = plan.detourNote,
		}
	end)
	-- back to the player's own build; keep only the planned skill group
	spec:RestoreUndoState(saved.state)
	spec.hashOverrides = saved.overrides
	spec:BuildAllDependsAndPaths()
	TREE.undo = nil
	build.characterLevel = saved.level
	if tempItem then
		build.itemsTab.slots["Weapon 1"]:SetSelItemId(saved.weapon or 0)
		build.itemsTab:DeleteItem(tempItem)
		build.itemsTab:PopulateSlots()
	end
	if not ok then
		for i = #list, 1, -1 do if list[i].label == PLAN_LABEL then table.remove(list, i) end end
		build.mainSocketGroup = math.min(math.max(1, saved.main or 1), math.max(1, #list))
	end
	build.buildFlag = true
	frame(2)
	if not ok then error(err, 0) end
	res.summary = B.summary()
	return res
end


---------------------------------------------------------------------------
-- Plan from a finished build (a recommended starter): its main skill, supports, passive tree and the
-- order to take that tree in become the plan. The player's own build is put back afterwards.
-- req.code = PoB code; req.spec = which passive tree of the build (default: the one with most points)
---------------------------------------------------------------------------
function B.plan_from_build(req)
	local savedCode = B.export().code
	local res
	local ok, err = pcall(function()
		B.load({ code = req.code, name = "Starter" })
		local goal = GOALS[req.goal] and req.goal or "balanced"
		-- builds often carry several trees (leveling stages): take the fullest one unless told otherwise
		local specs, pick, most = {}, tonumber(req.spec), -1
		local tt = build.treeTab
		for i, sp in ipairs(tt and tt.specList or {}) do
			local n = 0
			for _, node in pairs(sp.allocNodes) do if isNormalAlloc(node) then n = n + 1 end end
			t_insert(specs, { index = i, title = sp.title or ("Tree " .. i), points = n, version = sp.treeVersion })
			if not tonumber(req.spec) and n > most then most, pick = n, i end
		end
		if pick and tt and tt.specList[pick] and tt.activeSpec ~= pick then
			tt:SetActiveSpec(pick)
			build.buildFlag = true
			frame(2)
		end
		-- a tree made for an older game version is moved onto the current tree (nodes that are gone drop out)
		local converted
		if tt and latestTreeVersion and build.spec.treeVersion ~= latestTreeVersion and req.convert ~= false then
			local from, before = build.spec.treeVersion, usedNormalPoints()
			tt:ConvertToVersion(latestTreeVersion, true, false, true)
			build.buildFlag = true
			frame(2)
			converted = { from = from, to = latestTreeVersion, before = before, after = usedNormalPoints() }
		end
		local spec = build.spec
		local sum = B.summary()
		local plan = B.leveling_plan({ goal = goal, stages = req.stages, fast = true })
		local steps = {}
		for _, st in ipairs(plan.steps) do
			local nodes = {}
			for _, id in ipairs(st.ids or {}) do
				local n = spec.nodes[id]
				if n then
					local stats = {}
					for _, sdl in ipairs(n.sd or {}) do t_insert(stats, sdl) end
					t_insert(nodes, { id = id, name = n.dn, type = n.type, stats = stats })
				end
			end
			t_insert(steps, { n = st.n, name = st.name, type = st.type, level = st.level, points = st.points, nodes = nodes, dps = st.dps, ehp = st.ehp, life = st.life,
				stage = st.stage and req.stageNames and req.stageNames[st.stage] or nil })
		end
		local final, asc = {}, {}
		for id in pairs(allocatedSet()) do t_insert(final, id) end
		for id, node in pairs(spec.allocNodes) do
			if node.ascendancyName and node.type ~= "AscendClassStart" and node.type ~= "Normal" then
				local stats = {}
				for _, sdl in ipairs(node.sd or {}) do t_insert(stats, sdl) end
				t_insert(asc, { id = id, name = node.dn, type = node.type, stats = stats })
			end
		end
		table.sort(asc, function(a, b) return a.name < b.name end)
		local function gemOf(name, support)
			for _, g in pairs(build.data.gems) do
				if g.name == name and g.grantedEffect and (g.grantedEffect.support and true or false) == support then return g end
			end
		end
		local supportsInfo, mainGroup = {}, nil
		for _, g in ipairs(sum.groups) do if g.index == sum.mainGroup then mainGroup = g end end
		for _, s in ipairs(mainGroup and mainGroup.supports or {}) do
			local g = gemOf(s.name, true)
			t_insert(supportsInfo, { name = s.name, unlock = g and tierLevel(g) or 0 })
		end
		local mainGem = sum.mainSkill and gemOf(sum.mainSkill, false)
		local w = itemInSlot("Weapon 1")
		res = {
			className = spec.curClassName, ascendancy = spec.curAscendClassName, level = build.characterLevel, goal = goal,
			weapon = w and w.base and w.base.type or "none", weaponBase = w and w.baseName or nil,
			skill = sum.mainSkill, skillTags = mainGem and mainGem.tagString or nil, skillUnlock = mainGem and tierLevel(mainGem) or 0,
			supports = supportsInfo, candidates = {}, leveling = {}, steps = steps, final = final,
			stats = sum.stats, deficits = {}, points = #final, detourNote = plan.detourNote,
			groups = sum.groups, items = sum.items, ascNodes = asc, specs = specs, spec = pick, treeVersion = spec.treeVersion, converted = converted,
		}
	end)
	local ok2, err2 = pcall(B.load, { code = savedCode, name = "Last" })
	if not ok then error(err, 0) end
	if not ok2 then error(err2, 0) end
	return res
end

---------------------------------------------------------------------------
-- Put a build together from the parts a guide lists (class, passive node ids, ascendancy node ids,
-- skills with their supports) on the current passive tree, and hand it back as a PoB code.
-- The player's own build is put back afterwards.
-- req = { className, nodes = {id..}, asc = {id..}, attr = { {id, "str"|"dex"|"int"}.. },
--         groups = { { skill = name, supports = { name or slug.. } }.. }, main = n, weapon = type, level = n }
---------------------------------------------------------------------------
local function gemSlug(name)
	return (tostring(name):lower():gsub("['’]", ""):gsub("[^a-z0-9]+", "-"):gsub("^%-+", ""):gsub("%-+$", ""))
end

function B.build_from_parts(req)
	local savedCode = B.export().code
	local res
	local ok, err = pcall(function()
		__mainObject__.main:SetMode("BUILD", false, req.name or "Starter")
		frame(2)
		build = __mainObject__.main.modes["BUILD"]
		local spec, tree = build.spec, build.spec.tree
		local classId = tree.classNameMap[req.className or ""]
		if not classId then error("직업을 찾을 수 없습니다: " .. tostring(req.className)) end
		local list, missing, ascId, ascName = {}, {}, 0, nil
		for _, id in ipairs(req.nodes or {}) do
			id = tonumber(id)
			local n = id and spec.nodes[id]
			if n and not n.ascendancyName then t_insert(list, id) else t_insert(missing, id) end
		end
		for _, id in ipairs(req.asc or {}) do
			id = tonumber(id)
			local n = id and spec.nodes[id]
			local a = n and n.ascendancyName and tree.ascendNameMap[n.ascendancyName]
			if a and a.classId == classId and (ascId == 0 or a.ascendClassId == ascId) then
				ascId, ascName = a.ascendClassId, n.ascendancyName
				t_insert(list, id)
			else
				t_insert(missing, id)
			end
		end
		spec:ImportFromNodeList(nil, classId, ascId, 0, list, {}, {}, {}, nil)
		-- a node of the guide that our tree does not have leaves a gap, and everything behind the gap falls off:
		-- bridge short gaps with the nearest path
		local bridged = 0
		for _ = 1, 300 do
			local best, bestD
			for _, id in ipairs(list) do
				local n = spec.nodes[id]
				if n and not n.alloc and n.path and #n.path > 0 and (not bestD or #n.path < bestD) then best, bestD = n, #n.path end
			end
			if not best or bestD > 4 then break end
			spec:AllocNode(best)
			bridged = bridged + bestD - 1
		end
		local idx = { str = 1, dex = 2, int = 3 }
		for _, a in ipairs(req.attr or {}) do
			local id, i = tonumber(a[1]), idx[tostring(a[2]):lower()]
			local n = id and spec.nodes[id]
			if n and n.alloc and n.isAttribute and i then
				spec:SwitchAttributeNode(id, i)
				if spec.hashOverrides[id] then spec:ReplaceNode(spec.nodes[id], spec.hashOverrides[id]) end
			end
		end
		spec:BuildAllDependsAndPaths()
		-- nodes the tree cannot reach from the class start (the guide's tree is older than ours there) are dropped
		local seen, queue, o, orphans = {}, {}, 1, {}
		for _, n in pairs(spec.allocNodes) do
			if n.type == "ClassStart" or n.type == "AscendClassStart" then seen[n] = true; t_insert(queue, n) end
		end
		while queue[o] do
			local n = queue[o]; o = o + 1
			for _, m in ipairs(n.linked or {}) do
				if m.alloc and not seen[m] then seen[m] = true; t_insert(queue, m) end
			end
		end
		for id, n in pairs(spec.allocNodes) do
			if not seen[n] then t_insert(orphans, { id = id, name = n.dn }) end
		end
		for _, o2 in ipairs(orphans) do
			local n = spec.nodes[o2.id]
			n.alloc = false
			spec.allocNodes[o2.id] = nil
			spec.hashOverrides[o2.id] = nil
		end
		spec:BuildAllDependsAndPaths()
		spec:AddUndoState()
		local points = usedNormalPoints()
		build.characterLevel = math.max(1, math.min(100, tonumber(req.level) or levelForPoints(points)))
		build.characterLevelAutoMode = false
		local weaponName
		if req.weaponBase and req.weaponBase ~= "" then
			for key, base in pairs(build.data.itemBases) do
				if (base.name or key) == req.weaponBase and base.weapon then weaponName = req.weaponBase break end
			end
		end
		if weaponName or (req.weapon and req.weapon ~= "" and req.weapon ~= "none") then
			local text = weaponName and ("Rarity: NORMAL\n" .. weaponName .. "\n")
			if not text then text, weaponName = planWeaponText(req.weapon, build.characterLevel) end
			if text then
				local item = newItem(text)
				item:NormaliseQuality()
				item:BuildModList()
				build.itemsTab:AddItem(item, true)
				build.itemsTab.slots["Weapon 1"]:SetSelItemId(item.id)
				build.itemsTab:PopulateSlots()
			end
		end
		build.buildFlag = true
		frame(2)
		local bySlug = { [true] = {}, [false] = {} }
		for _, g in pairs(build.data.gems) do
			if g.grantedEffect and g.name then
				local sup = g.grantedEffect.support and true or false
				local s = gemSlug(g.name)
				if not bySlug[sup][s] or (g.Tier or 0) >= 1 then bySlug[sup][s] = g end
			end
		end
		local glist, missGems, added, mainIdx = build.skillsTab.socketGroupList, {}, 0, nil
		for gi, grp in ipairs(req.groups or {}) do
			local gd = bySlug[false][gemSlug(grp.skill or "")]
			if gd then
				local gems = { makeGem(gd) }
				for _, sname in ipairs(grp.supports or {}) do
					local sd = bySlug[true][gemSlug(sname)]
					if sd then t_insert(gems, makeGem(sd)) else t_insert(missGems, tostring(sname)) end
				end
				local group = { label = "", enabled = true, gemList = gems, mainActiveSkill = 1, mainActiveSkillCalcs = 1 }
				t_insert(glist, group)
				build.skillsTab:ProcessSocketGroup(group)
				added = added + 1
				if gi == (tonumber(req.main) or 1) then mainIdx = #glist end
			else
				t_insert(missGems, tostring(grp.skill))
			end
		end
		if added > 0 then build.mainSocketGroup = mainIdx or (#glist - added + 1) end
		build.buildFlag = true
		frame(2)
		local sum = B.summary()
		res = {
			code = B.export().code, className = spec.curClassName, ascendancy = spec.curAscendClassName, ascName = ascName,
			level = build.characterLevel, points = points, missingNodes = missing, orphans = orphans, missingGems = missGems, bridged = bridged,
			mainSkill = sum.mainSkill, weaponBase = weaponName, treeVersion = spec.treeVersion, stats = sum.stats, groups = sum.groups,
		}
	end)
	local ok2, err2 = pcall(B.load, { code = savedCode, name = "Last" })
	if not ok then error(err, 0) end
	if not ok2 then error(err2, 0) end
	return res
end


-- Support gems for one skill, only from tiers the character can have by now (rough: support tier T is
-- treated like a skill gem of level 2T-1, the same rule the build maker uses for skill tiers).
-- Without a weapon of the right kind a plain one is borrowed for the calculation, as the build maker does.
local SUPPORT_TIER_LEVEL = { 0, 6, 14, 22, 31 }

function B.skill_supports(req)
	local level = math.max(1, math.min(100, tonumber(req.level) or build.characterLevel or 1))
	local maxTier = 1
	for t, lv in ipairs(SUPPORT_TIER_LEVEL) do if level >= lv then maxTier = t end end
	local gd
	for _, g in pairs(build.data.gems) do
		if g.name == req.name and g.grantedEffect and not g.grantedEffect.support then gd = g break end
	end
	if not gd then error("스킬 젬을 찾지 못했습니다: " .. tostring(req.name)) end
	local savedLevel, savedWeapon = build.characterLevel, build.itemsTab.slots["Weapon 1"].selItemId
	local tempItem
	local ok, r = pcall(function()
		build.characterLevel = level
		if req.weapon and req.weapon ~= "" and req.weapon ~= "none" then
			local cur = build.itemsTab.items[savedWeapon or 0]
			if not (cur and cur.base and cur.base.type == req.weapon) then
				local text = planWeaponText(req.weapon, level)
				if text then
					tempItem = newItem(text)
					tempItem:NormaliseQuality()
					tempItem:BuildModList()
					build.itemsTab:AddItem(tempItem, true)
					build.itemsTab.slots["Weapon 1"]:SetSelItemId(tempItem.id)
					build.itemsTab:PopulateSlots()
				end
			end
		end
		build.buildFlag = true
		frame(1)
		local res, err = evalTempGroup(gd, function(idx)
			build.buildFlag = true
			frame(1)
			return B.support_optimize({ group = idx, slots = tonumber(req.slots) or 4, lineage = false, maxTier = maxTier })
		end)
		if not res then error(err or "보조 젬 계산 실패") end
		return res
	end)
	build.characterLevel = savedLevel
	if tempItem then
		build.itemsTab.slots["Weapon 1"]:SetSelItemId(savedWeapon or 0)
		build.itemsTab:DeleteItem(tempItem)
		build.itemsTab:PopulateSlots()
	end
	build.buildFlag = true
	frame(1)
	if not ok then error(r, 0) end
	local out = {}
	for _, c in ipairs(r.optimal) do
		local tier = 1
		for _, g in pairs(build.data.gems) do
			if g.name == c.name and g.grantedEffect and g.grantedEffect.support then tier = g.Tier or 1 break end
		end
		t_insert(out, { name = c.name, tier = tier, pct = r.nakedDPS > 0 and c.gain / r.nakedDPS * 100 or 0 })
	end
	table.sort(out, function(x, y) return x.pct > y.pct end)
	return { skill = req.name, maxTier = maxTier, level = level, supports = out, naked = r.nakedDPS }
end

-- Active skill gems the player can cut (tier 1 and up), for picking the skills used next to the main one.
function B.skill_gems()
	local out = {}
	for _, gd in pairs(build.data.gems) do
		local ge, tg = gd.grantedEffect, gd.tags or {}
		if ge and not ge.support and tg.grants_active_skill and (gd.Tier or 0) >= 1 and not gd.name:match("^Vaal ") then
			t_insert(out, { name = gd.name, tier = gd.Tier, unlock = tierLevel(gd), tags = gd.tagString })
		end
	end
	table.sort(out, function(a, b) return a.name < b.name end)
	return { gems = out }
end

-- Colour (str/dex/int) and proper name of gems, looked up by name or guide slug, for the game-style skill window.
-- req = { names = { name or slug.. } }. Gems PoB does not know yet come back with found = false.
function B.gem_info(req)
	local bySlug = {}
	for _, gd in pairs(build.data.gems) do
		if gd.name then
			local s = gemSlug(gd.name)
			local cur = bySlug[s]
			if not cur or (gd.Tier or 0) > (cur.Tier or 0) then bySlug[s] = gd end
		end
	end
	local out = {}
	for _, n in ipairs(req.names or {}) do
		local gd = bySlug[gemSlug(n)]
		if gd then
			local tg = gd.tags or {}
			local s_, d_, i_ = gd.reqStr or 0, gd.reqDex or 0, gd.reqInt or 0
			local col = (s_ > 0 or d_ > 0 or i_ > 0) and ((s_ >= d_ and s_ >= i_) and "r" or (d_ >= i_) and "g" or "b")
				or tg.strength and "r" or tg.dexterity and "g" or tg.intelligence and "b" or "w"
			out[n] = { found = true, name = gd.name, color = col, support = gd.grantedEffect and gd.grantedEffect.support or false,
				unlock = tierLevel(gd), tier = gd.Tier, req = { s_, d_, i_ } }
		else
			out[n] = { found = false }
		end
	end
	return { gems = out }
end

-- The passive tree as points and lines, for drawing it in the page the way the game shows it.
-- Ascendancy nodes and picture-only nodes are left out (the game shows the ascendancy in its own window).
function B.tree_layout(req)
	local tree = build.spec.tree
	local want = req and req.version or latestTreeVersion
	if want and build.spec.treeVersion ~= want then
		local ok, t = pcall(function() return __mainObject__.main:LoadTree(want) end)
		if ok and t and t.nodes then tree = t end
	end
	local nodes, links, groups, seen = {}, {}, {}, {}
	local typeCode = { Normal = 0, Notable = 1, Keystone = 2, Mastery = 3, Socket = 4, ClassStart = 5 }
	local function keep(n)
		return n and n.x and n.group and not n.ascendancyName and not n.isProxy and not (n.group and n.group.isProxy)
			and n.type ~= "OnlyImage" and n.type ~= "AscendClassStart" and typeCode[n.type] ~= nil
	end
	for id, n in pairs(tree.nodes) do
		if keep(n) then
			local g = n.group
			local gid = tostring(g.id or (g.x .. "," .. g.y))
			if not groups[gid] then groups[gid] = { math.floor(g.x * tree.scaleImage + 0.5), math.floor(g.y * tree.scaleImage + 0.5) } end
			t_insert(nodes, { id, math.floor(n.x + 0.5), math.floor(n.y + 0.5), typeCode[n.type], gid, n.o or 0,
				n.dn or "", n.isAttribute and 1 or 0, n.classesStart and table.concat(n.classesStart, ",") or "" })
			for _, oid in ipairs(n.linkedId or {}) do
				local other = tree.nodes[oid]
				if keep(other) and other.type ~= "Mastery" and n.type ~= "Mastery" then
					local a, b = math.min(id, other.id), math.max(id, other.id)
					local k = a * 100000 + b
					if not seen[k] then seen[k] = true; t_insert(links, { a, b }) end
				end
			end
		end
	end
	local radii = {}
	for i, r in ipairs(tree.orbitRadii or {}) do radii[i] = r * tree.scaleImage end
	return { version = tree.treeVersion or want, nodes = nodes, links = links, groups = groups, radii = radii }
end

-- Which nodes of a plan are already taken, and how many points are free.
function B.plan_state(req)
	local alloc = {}
	for _, id in ipairs(req.ids or {}) do
		local n = build.spec.nodes[id]
		if n and n.alloc then t_insert(alloc, id) end
	end
	local used = build.spec:CountAllocNodes()
	local level = build.characterLevel or 1
	local total, quest = pointsAtLevel(level), nil
	if req.done then
		-- quest passive points: only the ones the player has really collected (ticked off in the reward list)
		quest = 0
		for _, q in ipairs(data.questRewards or {}) do
			if q.questPoints and req.done[tostring(q.Area) .. "|" .. tostring(q.Info)] then quest = quest + q.questPoints end
		end
		-- the game log's own count wins when it has one ("패시브 스킬 포인트 N포인트를 획득")
		if tonumber(req.questPoints) then quest = tonumber(req.questPoints) end
		total = level - 1 + quest + num(mainOut().ExtraPoints)
	end
	return { alloc = alloc, used = used, unspent = total - used, level = build.characterLevel, quest = quest }
end

---------------------------------------------------------------------------
-- Patch-note overrides: number changes laid over PoB's data in memory (see updates.py).
-- Calling it again first takes out what the previous call put in.
---------------------------------------------------------------------------
local OVR_SOURCE = "PatchOverride"
local OVR_NODES = {}

function B.apply_overrides(req)
	local applied = { skills = {}, nodes = {}, missed = {}, unparsed = {} }
	-- undo the previous overrides
	for _, ge in pairs(build.data.skills) do
		for _, set in ipairs(ge.statSets or {}) do
			if set.baseMods then
				for i = #set.baseMods, 1, -1 do
					if set.baseMods[i].source == OVR_SOURCE then table.remove(set.baseMods, i) end
				end
			end
		end
	end
	local tree = build.spec.tree
	for node, sd in pairs(OVR_NODES) do
		node.sd = sd
		tree:ProcessStats(node)
	end
	OVR_NODES = {}
	-- skills: { name, more = % more damage, speed = % more attack/cast speed }
	for _, o in ipairs(req.skills or {}) do
		local found = false
		for _, gd in pairs(build.data.gems) do
			if gd.name == o.name and gd.grantedEffect then
				found = true
				for _, set in ipairs(gd.grantedEffect.statSets or {}) do
					set.baseMods = set.baseMods or {}
					if tonumber(o.more) then t_insert(set.baseMods, modLib.createMod("Damage", "MORE", tonumber(o.more), OVR_SOURCE)) end
					if tonumber(o.speed) then t_insert(set.baseMods, modLib.createMod("Speed", "MORE", tonumber(o.speed), OVR_SOURCE)) end
				end
			end
		end
		if found then t_insert(applied.skills, o.name) else t_insert(applied.missed, "스킬: " .. tostring(o.name)) end
	end
	-- nodes: { name or id, stats = { English lines as PoB writes them } }
	for _, o in ipairs(req.nodes or {}) do
		local found = false
		for id, node in pairs(tree.nodes) do
			if (o.id and id == tonumber(o.id)) or (not o.id and node.dn == o.name and not node.ascendancyName) then
				found = true
				if not OVR_NODES[node] then OVR_NODES[node] = node.sd end
				node.sd = {}
				for _, l in ipairs(o.stats or {}) do t_insert(node.sd, l) end
				tree:ProcessStats(node)
				for i, m in ipairs(node.mods or {}) do
					if not m.list or m.extra then t_insert(applied.unparsed, (node.dn or "?") .. ": " .. tostring(node.sd[i])) end
				end
			end
		end
		if found then t_insert(applied.nodes, o.name or tostring(o.id)) else t_insert(applied.missed, "노드: " .. tostring(o.name or o.id)) end
	end
	if build.spec.BuildAllDependsAndPaths then build.spec:BuildAllDependsAndPaths() end
	build.buildFlag = true
	frame(2)
	return applied
end

---------------------------------------------------------------------------
-- Town shopping hints: what a vendor could improve at the character's level.
---------------------------------------------------------------------------
function B.shop_hints(req)
	local level = build.characterLevel or 1
	local function bestBase(pred)
		local best, bestLv
		for key, base in pairs(build.data.itemBases) do
			local name = base.name or key
			if pred(base) and not name:match("^%[") then
				local lv = (base.req and base.req.level) or 0
				if lv <= level and (not bestLv or lv > bestLv or (lv == bestLv and name < best)) then best, bestLv = name, lv end
			end
		end
		return best, bestLv
	end
	local slots = {}
	for _, slotName in ipairs(GEAR_SLOTS) do
		local it = itemInSlot(slotName)
		local row = { slot = slotName, slotKo = SLOT_KO[slotName], empty = it == nil }
		if it and it.base then
			local b = it.base
			row.base, row.type, row.subType = it.baseName, b.type, b.subType
			row.baseLevel = (b.req and b.req.level) or 0
			if b.weapon or b.armour then
				local n, lv = bestBase(function(x) return x.type == b.type and x.subType == b.subType and (x.weapon ~= nil) == (b.weapon ~= nil) end)
				if n and lv > row.baseLevel then row.better, row.betterLevel = n, lv end
			end
		end
		t_insert(slots, row)
	end
	local want
	if req.weapon and req.weapon ~= "" and req.weapon ~= "none" then
		local n, lv = bestBase(function(x) return x.type == req.weapon and x.weapon end)
		if n then want = { type = req.weapon, base = n, level = lv } end
	end
	local out = mainOut()
	return { level = level, slots = slots, want = want, stats = snapshot(out) }
end

function B.char_stats(req)
	local input = build.configTab.input
	local saved = { level = build.characterLevel, auto = build.characterLevelAutoMode, input = {} }
	local done = req.done or {}
	if tonumber(req.penalty) then  -- elemental resistance penalty of the act the character is in
		saved.input.resistancePenalty = input.resistancePenalty == nil and "__nil" or input.resistancePenalty
		input.resistancePenalty = tonumber(req.penalty)
	end
	for _, q in ipairs(data.questRewards or {}) do
		if q.useConfig ~= false then
			local key = "quest" .. q.Description .. q.Area .. q.Info
			saved.input[key] = input[key] == nil and "__nil" or input[key]
			local d = done[q.Area .. "|" .. q.Info]
			if q.Stat then
				input[key] = d and true or false
			elseif q.Options then
				input[key] = (type(d) == "string" and d ~= "") and d or "None"
			end
		end
	end
	if tonumber(req.level) then
		build.characterLevel = math.max(1, math.min(100, tonumber(req.level)))
		build.characterLevelAutoMode = false
	end
	local function recalc()
		build.configTab:BuildModList()
		build.buildFlag = true
		frame(2)
	end
	local ok, res = pcall(function()
		recalc()
		local out = mainOut()
		local s = { level = build.characterLevel }
		for _, k in ipairs({ "Str", "Dex", "Int", "FireResist", "ColdResist", "LightningResist", "ChaosResist",
			"FireResistOverCap", "ColdResistOverCap", "LightningResistOverCap", "ChaosResistOverCap",
			"Life", "Mana", "EnergyShield", "Spirit" }) do
			s[k] = num(out[k])
		end
		return s
	end)
	build.characterLevel, build.characterLevelAutoMode = saved.level, saved.auto
	for k, v in pairs(saved.input) do
		if v == "__nil" then input[k] = nil else input[k] = v end
	end
	recalc()
	if not ok then error(res) end
	return res
end

function B.area_info(req)
	local id = tostring(req.id or "")
	local a = data.worldAreas and data.worldAreas[id]
	if not a then return { id = id, known = false } end
	-- permanent quest rewards handed out in this area (passive points, resistances, spirit...)
	local rewards = {}
	for _, q in ipairs(data.questRewards or {}) do
		if q.Area and a.baseName and q.Area:lower() == a.baseName:lower() then
			local opts
			if q.Options then
				opts = {}
				for _, o in ipairs(q.Options) do t_insert(opts, (o:gsub("\n\t", "\n"))) end
			end
			t_insert(rewards, { info = q.Info, stat = q.Stat, points = q.questPoints, options = opts })
		end
	end
	return {
		rewards = rewards,
		id = id, known = true, name = a.name, baseName = a.baseName, description = a.description,
		act = a.act, level = a.level, isMap = a.isMap, isHideout = a.isHideout, isTown = a.isTown,
		tags = a.tags, monsters = a.monsterVarieties, bosses = a.bossVarieties,
	}
end

---------------------------------------------------------------------------
-- Crafting: which options can still roll on the item in a slot, and how likely each is
---------------------------------------------------------------------------
function B.craft_pool(req)
	local cur = itemInSlot(req.slot)
	if not cur then error("이 부위(" .. (SLOT_KO[req.slot] or req.slot) .. ")에 장착된 아이템이 없습니다.") end
	local ilvl = tonumber(req.ilvl) or tonumber(cur.itemLevel) or 82
	local pool = cur.affixes or data.itemMods.Item
	local have, counts = {}, { Prefix = 0, Suffix = 0 }
	for typ, list in pairs({ Prefix = cur.prefixes or {}, Suffix = cur.suffixes or {} }) do
		for _, a in ipairs(list) do
			local m = a.modId and pool[a.modId]
			if m then have[m.group or a.modId] = true; counts[typ] = counts[typ] + 1 end
		end
	end
	local groups, totals = {}, { Prefix = 0, Suffix = 0 }
	for modId, mod in pairs(pool) do
		if (mod.type == "Prefix" or mod.type == "Suffix") and (mod.level or 1) <= ilvl then
			local w = cur:GetModSpawnWeight(mod)
			if w > 0 then
				local gk = mod.group or modId
				if not have[gk] then totals[mod.type] = totals[mod.type] + w end
				local key = gk .. "|" .. mod.type
				local g = groups[key]
				if not g then g = { group = gk, type = mod.type, weight = 0, tiers = 0, topLevel = -1, have = have[gk] or false }; groups[key] = g end
				g.weight = g.weight + w
				g.tiers = g.tiers + 1
				if (mod.level or 1) > g.topLevel then
					g.topLevel = mod.level or 1
					g.topWeight = w
					g.affix = mod.affix
					g.lines = {}
					for i = 1, #mod do t_insert(g.lines, mod[i]) end
				end
			end
		end
	end
	local list = {}
	for _, g in pairs(groups) do t_insert(list, g) end
	table.sort(list, function(a, b) return a.weight > b.weight end)
	return { slot = req.slot, slotKo = SLOT_KO[req.slot], item = itemName(cur), ilvl = ilvl, rarity = cur.rarity,
		totals = totals, counts = counts, explicit = #(cur.explicitModLines or {}), groups = list }
end

-- Options worth searching the trade site for: the best few for damage and for survival on one slot
function B.upgrade_lines(req)
	local r = B.affix_values({ slot = req.slot, ilvl = req.ilvl, roll = req.roll or 0.5 })
	local seen, out = {}, {}
	local function take(list, key, n)
		local c = 0
		for _, x in ipairs(list) do
			if c >= n then break end
			if (x.delta[key] or 0) > 0 and not seen[x.group or x.lines[1]] then
				seen[x.group or x.lines[1]] = true
				c = c + 1
				t_insert(out, { lines = x.lines, why = key, gain = x.delta[key], type = x.type })
			end
		end
	end
	take(r.results, "dps", tonumber(req.nDps) or 2)
	local byDef = {}
	for _, x in ipairs(r.results) do t_insert(byDef, x) end
	table.sort(byDef, function(a, b) return (a.delta.TotalEHP or 0) > (b.delta.TotalEHP or 0) end)
	take(byDef, "TotalEHP", tonumber(req.nDef) or 2)
	local cur = itemInSlot(req.slot)
	return { slot = req.slot, slotKo = SLOT_KO[req.slot], item = r.item, base = r.base, lines = out,
		baseType = cur and cur.base and cur.base.type, baseName = cur and cur.baseName }
end

-- Loot filter helper: weapon/armour kinds this build actually uses
function B.build_gear_types()
	local types, armour = {}, {}
	for _, slotName in ipairs(GEAR_SLOTS) do
		local it = itemInSlot(slotName)
		if it and it.base then
			if slotName:match("^Weapon") then
				types[it.base.type or "?"] = true
			elseif it.base.armour then
				local a = it.base.armour
				local k = ((a.Armour or a.ArmourBaseMin or 0) > 0 and "ar" or "") .. ((a.Evasion or a.EvasionBaseMin or 0) > 0 and "ev" or "") .. ((a.EnergyShield or a.EnergyShieldBaseMin or 0) > 0 and "es" or "")
				if k ~= "" then armour[k] = true end
			end
		end
	end
	local t, a = {}, {}
	for k in pairs(types) do t_insert(t, k) end
	for k in pairs(armour) do t_insert(a, k) end
	return { weapons = t, armour = a, level = build.characterLevel, className = build.spec.curClassName }
end

---------------------------------------------------------------------------
-- Free in-game guide (no AI): the next passive to take, and which quest reward option is best
---------------------------------------------------------------------------
local function pctOf(d, base) if base and base > 0 then return d / base * 100 end return 0 end

function B.guide_passive(req)
	local used = build.spec:CountAllocNodes()
	local unspent = pointsAtLevel(build.characterLevel or 1) - used
	local res = { unspent = unspent, used = used, level = build.characterLevel }
	if unspent <= 0 then return res end
	local calcFunc, baseOut = calculator()
	local base = snapshot(baseOut)
	local best
	for id, node in pairs(build.spec.nodes) do
		if not node.alloc and node.path and #node.path > 0 and node.pathDist and node.pathDist <= 5
			and not node.ascendancyName and node.type ~= "ClassStart" and node.type ~= "AscendClassStart"
			and (node.type == "Notable" or node.type == "Keystone" or (node.type == "Normal" and node.pathDist == 1)) then
			local add = {}
			for _, n in ipairs(node.path) do add[n] = true end
			local ok, out = pcall(calcFunc, { addNodes = add })
			if ok and out then
				local d = delta(base, snapshot(out))
				local dps, ehp = pctOf(d.dps, base.dps), pctOf(d.TotalEHP, base.TotalEHP)
				local score = (dps + ehp * 0.6) / node.pathDist
				if node.type == "Keystone" then score = score - 1000 end  -- keystones change how a build plays: never auto-suggest
				if not best or score > best.score then
					best = { score = score, node = node, dps = dps, ehp = ehp, life = d.Life }
				end
			end
		end
	end
	if not best then return res end
	local function info(n)
		local stats = {}
		for _, s in ipairs(n.sd or {}) do t_insert(stats, s) end
		return { id = n.id, name = n.dn, type = n.type, stats = stats }
	end
	local nxt = best.node.path[#best.node.path]
	for _, n in ipairs(best.node.path) do  -- the step that touches the allocated tree
		for _, l in ipairs(n.linked or {}) do
			if l.alloc then nxt = n end
		end
	end
	res.target = info(best.node)
	res.target.cost = best.node.pathDist
	res.target.dps, res.target.ehp, res.target.life = best.dps, best.ehp, best.life
	res.next = info(nxt)
	return res
end

function B.reward_options(req)
	local input = build.configTab.input
	local q
	for _, x in ipairs(data.questRewards or {}) do
		if x.Options and (x.Area .. "|" .. x.Info) == req.id then q = x end
	end
	if not q then return { options = {} } end
	local key = "quest" .. q.Description .. q.Area .. q.Info
	local saved = input[key]
	local function calc(v)
		input[key] = v
		build.configTab:BuildModList()
		build.buildFlag = true
		frame(2)
		return snapshot(mainOut())
	end
	local ok, res = pcall(function()
		local base = calc("None")
		local list = {}
		for _, opt in ipairs(q.Options) do
			local s = calc(opt)
			local d = delta(base, s)
			t_insert(list, { option = opt, dps = pctOf(d.dps, base.dps), ehp = pctOf(d.TotalEHP, base.TotalEHP), life = d.Life,
				fire = d.FireResist, cold = d.ColdResist, lightning = d.LightningResist, chaos = d.ChaosResist })
		end
		return list
	end)
	input[key] = saved
	build.configTab:BuildModList()
	build.buildFlag = true
	frame(2)
	if not ok then error(res) end
	return { options = res }
end

---------------------------------------------------------------------------
-- Dispatcher
---------------------------------------------------------------------------
function __bridge(reqText)
	local req = json.decode(reqText)
	local fn = B[req.cmd]
	if not fn then return json.encode({ ok = false, error = "unknown command " .. tostring(req.cmd) }) end
	if not build then build = __mainObject__.main.modes["BUILD"] end
	local ok, res = xpcall(function() return fn(req) end, debug.traceback)
	if ok then
		return json.encode({ ok = true, data = res }, { exception = function() return "null" end })
	else
		local msg = tostring(res)
		local short = msg:match("^[^\n]*") or msg
		short = short:gsub("^[^:]+:%d+: ", "")
		return json.encode({ ok = false, error = short, trace = msg })
	end
end
