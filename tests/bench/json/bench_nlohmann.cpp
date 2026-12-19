#include <cstdio>
#include <fstream>
#include <string>
#include <nlohmann/json.hpp>
int main() {
  std::ifstream in("build/json_bench.json", std::ios::binary);
  if (!in) return 2;
  std::string data((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
  int ok = 0;
  for (int i = 0; i < 100; ++i) {
    try { auto root = nlohmann::json::parse(data); (void)root; ok++; } catch (...) {}
  }
  std::printf("%d\n%zu\n", ok, data.size());
  return 0;
}
