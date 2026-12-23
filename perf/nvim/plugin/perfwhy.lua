-- :PerfWhy and :PerfClear. The work is in lua/perfwhy.lua, loaded on first use. docs/PERF.md says how to add this folder.
if vim.g.loaded_perfwhy then
  return
end
vim.g.loaded_perfwhy = true

vim.api.nvim_create_user_command('PerfWhy', function(a)
  require('perfwhy').why(a.args ~= '' and a.args or nil, a.bang)
end, { nargs = '?', bang = true, desc = 'Why is the function under the cursor (or the named one) slow? With ! save the file first' })

vim.api.nvim_create_user_command('PerfClear', function()
  require('perfwhy').clear()
end, { desc = 'Remove what :PerfWhy shows, and stop it if it is running' })
