-- Shows why the function under the cursor is slow, at the lines that cost the most. It runs perf/cli.py in the background and only
-- draws what the record says; nothing here knows any hardware.
local M = {}
local ns = vim.api.nvim_create_namespace('perfwhy')
local group = vim.api.nvim_create_augroup('perfwhy', { clear = true })
local here = vim.uv.fs_realpath(debug.getinfo(1, 'S').source:sub(2))

M.config = {
  cmd = { 'python3', vim.fs.joinpath(vim.fs.dirname(vim.fs.dirname(vim.fs.dirname(here))), 'cli.py') },
  args = {}, -- added to every run, such as { '--threads', '4' }
  on_save = false, -- run again after a save, in a buffer where :PerfWhy has been used
  lines = 10, -- mark at most this many lines
  window = true, -- the small window with the answer
}

local jobs = {} -- buffer -> { run, proc }; a run that is no longer the buffer's own is ignored when it ends
local asked = {} -- buffer -> the function last asked about, or false for the whole file
local win -- the answer's window
local count = 0

local function clean(s)
  return (tostring(s):gsub('%c', ' '))
end

local function percent(v)
  return v > 0 and v < 0.005 and '<1%' or string.format('%.0f%%', v * 100)
end

local function close()
  if win and vim.api.nvim_win_is_valid(win) then
    vim.api.nvim_win_close(win, true)
  end
  win = nil
end

-- A small window at the bottom right that never takes the cursor.
local function show(text)
  close()
  if not M.config.window then
    return
  end
  local width = math.max(20, math.min(70, vim.o.columns - 4))
  local lines = {}
  for _, para in ipairs(text) do
    local line = ''
    for word in clean(para):gmatch('%S+') do
      if line ~= '' and vim.fn.strdisplaywidth(line .. ' ' .. word) > width then
        lines[#lines + 1], line = line, word
      else
        line = line == '' and word or line .. ' ' .. word
      end
    end
    lines[#lines + 1] = line
  end
  local buf = vim.api.nvim_create_buf(false, true)
  vim.bo[buf].bufhidden = 'wipe'
  vim.api.nvim_buf_set_lines(buf, 0, -1, false, lines)
  local ok, got = pcall(vim.api.nvim_open_win, buf, false, {
    relative = 'editor',
    anchor = 'SE',
    row = vim.o.lines - vim.o.cmdheight - 1,
    col = vim.o.columns,
    width = width,
    height = math.max(1, math.min(#lines, vim.o.lines - 6)),
    style = 'minimal',
    border = 'rounded',
    title = ' why ',
    focusable = false,
    noautocmd = true,
  })
  win = ok and got or nil
end

-- The largest cause in a line's `causes`, which are ids, { id, share } or id -> share.
local function main_cause(causes)
  local best, most = nil, -1
  for k, c in pairs(type(causes) == 'table' and causes or {}) do
    local id, share = c, type(k) == 'number' and -k / 1e6 or 0 -- plain ids: the first one
    if type(c) == 'table' then
      id, share = c.id, tonumber(c.share) or share
    elseif type(k) == 'string' then
      id, share = k, tonumber(c) or 0
    end
    if id and share > most then
      best, most = id, share
    end
  end
  return best
end

-- The function around the cursor: from the syntax tree when there is a parser, or else the nearest less indented line above
-- that looks like a definition.
local function under_cursor(buf)
  local row, col = unpack(vim.api.nvim_win_get_cursor(0))
  local ok, node = pcall(function()
    vim.treesitter.get_parser(buf):parse({ row - 1, row })
    return vim.treesitter.get_node({ bufnr = buf, pos = { row - 1, col } })
  end)
  while ok and node do
    local kind = node:type()
    if kind:find('function') and (kind:find('definition') or kind:find('declaration') or kind:find('item')) or kind:find('method_def') then
      local name = node:field('name')[1]
      local inner = node:field('declarator')[1]
      while inner and not name do
        local nxt = inner:field('declarator')[1]
        if not nxt and inner:type():find('identifier') then
          name = inner
        end
        inner = nxt
      end
      if name then
        return vim.treesitter.get_node_text(name, buf)
      end
    end
    node = node:parent()
  end
  local skip = { ['if'] = 1, ['for'] = 1, ['while'] = 1, ['switch'] = 1, ['return'] = 1, ['else'] = 1, ['catch'] = 1, ['sizeof'] = 1, ['do'] = 1 }
  local depth = math.huge
  local lines = vim.api.nvim_buf_get_lines(buf, math.max(0, row - 2000), row, false)
  for i = #lines, 1, -1 do
    local line = lines[i]
    local indent = #line:match('^%s*')
    if line:find('%S') and (indent < depth or i == #lines) then
      local name = line:match('^%s*def%s+([%w_]+)') or line:match('^%s*async%s+def%s+([%w_]+)') or line:match('^%s*[%w_]*%s*fn%s+([%w_]+)')
      if not name and not line:find(';%s*$') and not line:find('^%s*[#/*]') and not line:find('=') then
        name = line:match('[%w_>*&]%s+[*&]*([%a_][%w_]*)%s*%(')
      end
      if name and not skip[name] then
        return name
      end
      if not line:find('^%s*[{})]') then -- a brace on its own line is still inside or beside the definition
        depth = math.min(depth, math.max(indent, 1))
      end
    end
  end
end

local function stop(buf)
  local job = jobs[buf]
  jobs[buf] = nil
  if job and job.proc then
    pcall(job.proc.kill, job.proc, 'sigterm')
  end
end

local function hint()
  for name, link in pairs({ PerfWhyLine = 'DiagnosticVirtualTextWarn', PerfWhyOld = 'Comment' }) do
    vim.api.nvim_set_hl(0, name, { link = link, default = true })
  end
end

-- After an edit the numbers belong to the old text: say so at each mark, once, and close the window.
local function watch(buf, tick)
  vim.api.nvim_clear_autocmds({ group = group, buffer = buf })
  vim.api.nvim_create_autocmd({ 'TextChanged', 'TextChangedI' }, {
    group = group,
    buffer = buf,
    callback = function()
      if vim.api.nvim_buf_get_changedtick(buf) == tick then
        return
      end
      for _, m in ipairs(vim.api.nvim_buf_get_extmarks(buf, ns, 0, -1, { details = true })) do
        local said = m[4].virt_text and m[4].virt_text[1][1] or ''
        vim.api.nvim_buf_set_extmark(buf, ns, m[2], 0, { id = m[1], virt_text = { { said .. ' (before your edit)', 'PerfWhyOld' } }, hl_mode = 'combine' })
      end
      close()
      return true -- only once
    end,
  })
end

local function draw(buf, rec, tick)
  local file = vim.uv.fs_realpath(vim.api.nvim_buf_get_name(buf))
  local lines = vim.tbl_filter(function(l)
    local f = tostring(l.file)
    return (vim.uv.fs_realpath(f) or vim.uv.fs_realpath(vim.fs.joinpath(vim.fs.dirname(file or ''), f))) == file
  end, rec.lines)
  table.sort(lines, function(a, b)
    return a.share > b.share
  end)
  for i = 1, math.min(#lines, M.config.lines) do
    local l = lines[i]
    if type(l.line) == 'number' and l.line >= 1 and l.line <= vim.api.nvim_buf_line_count(buf) then
      local cause = main_cause(l.causes)
      local said = ('  %s%s, %s'):format(percent(l.share), cause and ' ' .. clean(cause) or '', clean(l.source))
      vim.api.nvim_buf_set_extmark(buf, ns, l.line - 1, 0, { virt_text = { { said, 'PerfWhyLine' } }, hl_mode = 'combine' })
    end
  end
  watch(buf, tick)
  if buf ~= vim.api.nvim_get_current_buf() then
    return
  end
  local causes = {}
  table.sort(rec.causes, function(a, b)
    return a.share > b.share
  end)
  for i = 1, math.min(3, #rec.causes) do
    causes[i] = rec.causes[i].id .. ' ' .. percent(rec.causes[i].share)
  end
  causes[#causes + 1] = 'unexplained ' .. percent(rec.unexplained)
  local m = rec.metric
  local text = { rec.answer, ('%.4g %s, %s'):format(m.value, m.unit, m.source), table.concat(causes, ', ') }
  if type(rec.limit) == 'table' and rec.limit.unit == m.unit and rec.limit.value > 0 then
    text[2] = text[2] .. (', %.3gx the limit (%s)'):format(m.value / rec.limit.value, rec.limit.source)
  end
  if rec.advice[1] then
    text[#text + 1] = 'Try: ' .. rec.advice[1].try
  end
  if #rec.caveats > 0 then
    text[#text + 1] = ('Keep in mind: %s%s'):format(rec.caveats[1], #rec.caveats > 1 and (' (and %d more)'):format(#rec.caveats - 1) or '')
  end
  show(text)
end

local function start(buf, name)
  stop(buf)
  hint()
  asked[buf] = name or false
  count = count + 1
  local run, tick = count, vim.api.nvim_buf_get_changedtick(buf)
  local file = vim.api.nvim_buf_get_name(buf)
  local cmd = vim.list_extend(vim.deepcopy(M.config.cmd), { 'why', '--json' })
  vim.list_extend(cmd, M.config.args)
  vim.list_extend(cmd, { '--', file .. (name and ':' .. name or '') })
  show({ 'Running ' .. (name or vim.fs.basename(file)) .. '. You can keep working.' })
  jobs[buf] = { run = run }
  local ok, proc = pcall(vim.system, cmd, { text = true }, function(got)
    -- decoded here, off the main loop's drawing, so that a large record costs one short step there
    local good, rec = pcall(vim.json.decode, got.stdout or '', { luanil = { object = true } })
    vim.schedule(function()
      if not (jobs[buf] and jobs[buf].run == run) then
        return
      end
      jobs[buf] = nil
      if not vim.api.nvim_buf_is_valid(buf) then
        return
      end
      if got.code ~= 0 or not good or type(rec) ~= 'table' then
        local said = vim.trim(got.stderr or '')
        return show({ said ~= '' and said:sub(-600) or ('It ended with code %d and said nothing.'):format(got.code) })
      end
      if vim.api.nvim_buf_get_changedtick(buf) ~= tick then
        return show({ rec.answer, 'You edited the file while this ran, so no lines are marked. Save and run :PerfWhy again.' })
      end
      vim.api.nvim_buf_clear_namespace(buf, ns, 0, -1)
      local drawn, err = pcall(draw, buf, rec, tick)
      if not drawn then
        show({ 'The record could not be drawn: ' .. tostring(err) })
      end
    end)
  end)
  if not ok then
    jobs[buf] = nil
    return show({ ('%s could not be started: %s'):format(cmd[1], tostring(proc)) })
  end
  if jobs[buf] and jobs[buf].run == run then
    jobs[buf].proc = proc
  end
end

--- Explain a function in the current buffer, or the one under the cursor. `save` writes the file first.
function M.why(name, save)
  local buf = vim.api.nvim_get_current_buf()
  if vim.bo[buf].buftype ~= '' or vim.api.nvim_buf_get_name(buf) == '' then
    return show({ 'Open a source file first: this buffer has no file.' })
  end
  if vim.bo[buf].modified then
    if not save then
      return show({ 'The file on disk is what runs, and this buffer has changes. Save it, or use :PerfWhy!' })
    end
    asked[buf] = nil -- so that a refresh on save doesn't start a second run
    vim.cmd('silent write')
  end
  start(buf, name or under_cursor(buf))
end

--- Remove the marks and the window from the current buffer, and stop its run.
function M.clear()
  local buf = vim.api.nvim_get_current_buf()
  stop(buf)
  asked[buf] = nil
  vim.api.nvim_buf_clear_namespace(buf, ns, 0, -1)
  vim.api.nvim_clear_autocmds({ group = group, buffer = buf })
  close()
end

--- Optional: change any of M.config.
function M.setup(opts)
  M.config = vim.tbl_extend('force', M.config, opts or {})
end

local always = vim.api.nvim_create_augroup('perfwhy_always', { clear = true })
vim.api.nvim_create_autocmd('BufWritePost', {
  group = always,
  callback = function(a)
    if M.config.on_save and asked[a.buf] ~= nil then
      start(a.buf, asked[a.buf] or nil)
    end
  end,
})
vim.api.nvim_create_autocmd('BufLeave', {
  group = always,
  callback = close,
})
vim.api.nvim_create_autocmd({ 'BufWipeout', 'BufDelete' }, {
  group = always,
  callback = function(a)
    stop(a.buf)
    asked[a.buf] = nil
  end,
})
vim.api.nvim_create_autocmd('VimLeavePre', {
  group = always,
  callback = function()
    for buf in pairs(jobs) do
      stop(buf)
    end
  end,
})

return M
