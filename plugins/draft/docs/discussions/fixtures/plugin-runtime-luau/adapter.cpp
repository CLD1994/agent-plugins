#include <stdlib.h>
#include "lua.h"
#include "lualib.h"
#include "luacode.h"
using cb_t = int (*)();
static int call_host(lua_State* L) {
  auto cb = *static_cast<cb_t*>(lua_touserdata(L, lua_upvalueindex(1)));
  lua_pushinteger(L, cb());
  return 1;
}
#define API extern "C" __attribute__((visibility("default")))
API char* draft_compile(const char* code, size_t n, size_t* bn) { return luau_compile(code, n, nullptr, bn); }
API lua_State* draft_load(char* bytes, size_t len, cb_t cb) {
  lua_State* L = luaL_newstate();
  if (!L) return nullptr;
  lua_newtable(L);
  *static_cast<cb_t*>(lua_newuserdata(L, sizeof(cb_t))) = cb;
  lua_pushcclosure(L, call_host, "count_due", 1);
  lua_setfield(L, -2, "count_due");
  lua_setglobal(L, "draft");
  luaL_sandbox(L);
  if (luau_load(L, "fixture", bytes, len, 0)) { lua_close(L); return nullptr; }
  return L;
}
API int draft_run(lua_State* L) {
  if (lua_pcall(L, 0, 1, 0)) return -1;
  int ok=0;
  int result=lua_tointegerx(L,-1,&ok);
  return ok ? result : -2;
}
API void draft_destroy(lua_State* L, char* bytes) { if (L) lua_close(L); free(bytes); }
