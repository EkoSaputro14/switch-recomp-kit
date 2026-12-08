// Host CLI unpacker for Switch NSP/XCI/Update/DLC using nxi (android/wonder/importer/nximport.cpp).
// Usage: nxunpack --mode <exefs|update|dlc|full> --out <dir> [--title <hex>] <prod.keys> [title.keys] <file.nsp|xci>...
#include <fcntl.h>
#include <unistd.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "nximport.h"

int main(int argc, char** argv) {
    std::string mode = "exefs";
    nxi::Options opt;
    opt.keep_exefs = true;
    std::vector<nxi::InputFile> inputs;

    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--mode" && i + 1 < argc) {
            mode = argv[++i];
        } else if (a == "--out" && i + 1 < argc) {
            opt.out_dir = argv[++i];
        } else if (a == "--title" && i + 1 < argc) {
            opt.title_id = strtoull(argv[++i], nullptr, 16);
        } else {
            int fd = open(argv[i], O_RDONLY | O_CLOEXEC);
            if (fd < 0) {
                std::fprintf(stderr, "cannot open %s\n", argv[i]);
                for (auto& in : inputs) close(in.fd);
                return 2;
            }
            const char* slash = std::strrchr(argv[i], '/');
            inputs.push_back({slash ? slash + 1 : argv[i], fd});
        }
    }

    if (opt.out_dir.empty() || inputs.empty()) {
        std::fprintf(stderr, "usage: nxunpack --mode <exefs|update|dlc|full> --out <dir> [--title <hex>] <prod.keys> [title.keys] <nsp|xci>...\n");
        for (auto& in : inputs) close(in.fd);
        return 2;
    }

    opt.on_log = [](const std::string& line) { std::fprintf(stderr, "%s\n", line.c_str()); };

    std::string err;
    int rc = 0;
    if (mode == "exefs") {
        rc = nxi::run_extract_exefs(inputs, opt, err);
    } else if (mode == "update") {
        rc = nxi::run_extract_update_overlay(inputs, opt, err);
    } else if (mode == "dlc") {
        std::vector<int> indices;
        rc = nxi::run_import_dlc(inputs, opt, indices, err);
        if (rc == 0) {
            std::fprintf(stderr, "imported dlc indices:");
            for (int idx : indices) std::fprintf(stderr, " %d", idx);
            std::fprintf(stderr, "\n");
        }
    } else if (mode == "full") {
        rc = nxi::run_import(inputs, opt, err);
    } else {
        std::fprintf(stderr, "unknown mode: %s (expected exefs, update, dlc, or full)\n", mode.c_str());
        for (auto& in : inputs) close(in.fd);
        return 2;
    }

    for (auto& in : inputs) close(in.fd);
    if (rc != 0) {
        std::fprintf(stderr, "nxunpack error (%d): %s\n", rc, err.c_str());
    }
    return rc;
}
