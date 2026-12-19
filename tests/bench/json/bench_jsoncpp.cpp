#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <memory>
#include <string>
#include <json/json.h>
int main() {
  std::ifstream in("build/json_bench.json", std::ios::binary);
  if (!in) return 2;
  std::string data((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
  Json::CharReaderBuilder builder;
  int ok = 0;
  for (int i = 0; i < 100; ++i) {
    std::unique_ptr<Json::CharReader> reader(builder.newCharReader());
    Json::Value root; std::string errs;
    if (reader->parse(data.data(), data.data() + data.size(), &root, &errs)) ok++;
  }
  std::printf("%d\n%zu\n", ok, data.size());
  return 0;
}
