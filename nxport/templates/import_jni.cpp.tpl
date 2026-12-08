// On-device import for __TITLE__ (lib__SLUG__import.so, loaded by ImportActivity in ":import"):
//   1. nxi::run_import: <data>/extract/romfs and <data>/exefs/{main,sdk}
//   2. nxi::run_import_dlc: <data>/aoc/<index>
//   3. Initialize <data>/spirv/ (NVN shaders are translated on-the-fly via libspirvharness.so)
#include <fcntl.h>
#include <jni.h>
#include <sys/stat.h>
#include <unistd.h>

#include <atomic>
#include <cstdio>
#include <mutex>
#include <string>
#include <vector>

#include "nximport.h"

namespace {

std::atomic<int> g_phase{0}, g_done{0}, g_total{0};
std::atomic<bool> g_cancel{false};
std::mutex g_error_lock;
std::string g_error;

void set_error(const std::string& e) {
    std::lock_guard lk(g_error_lock);
    g_error = e;
}

std::string jstr(JNIEnv* env, jstring s) {
    if (!s) return {};
    const char* c = env->GetStringUTFChars(s, nullptr);
    std::string out = c ? c : "";
    if (c) env->ReleaseStringUTFChars(s, c);
    return out;
}

int fail(const std::string& e) {
    set_error(e);
    g_phase = 0;
    return 1;
}

std::string build_id(const std::string& main) {
    unsigned char id[8];
    int fd = open(main.c_str(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) return {};
    bool ok = pread(fd, id, 8, 0x40) == 8;
    close(fd);
    if (!ok) return {};
    char hex[17];
    for (int i = 0; i < 8; i++) std::snprintf(hex + 2 * i, 3, "%02X", id[i]);
    return hex;
}

int init_spirv_dir(const std::string& id, const std::string& base_name, const std::string& update_name,
                   const std::string& data_dir) {
    g_phase = 4;
    const std::string out = data_dir + "/spirv";
    mkdir(out.c_str(), 0755);
    const std::string tsv = out + "/results.tsv";
    if (access(tsv.c_str(), F_OK) != 0) {
        if (FILE* f = std::fopen(tsv.c_str(), "w")) {
            std::fprintf(f, "hash\tresources\n");
            std::fclose(f);
        }
    }
    if (FILE* f = std::fopen((out + "/import.txt").c_str(), "w")) {
        std::fprintf(f, "%s\n%s\n%s\nruntimetranslate\n", base_name.c_str(), update_name.c_str(), id.c_str());
        std::fclose(f);
    }
    g_phase = 5;
    return 0;
}

int run(int base_fd, const std::string& base_name, int update_fd, const std::string& update_name, const std::string& keys,
        const std::string& title_keys, const std::string& data_dir, const std::string& /*work_dir*/, int /*jobs*/) {
    g_phase = 1, g_done = 0, g_total = 0, g_cancel = false;
    set_error("");
    std::vector<nxi::InputFile> in;
    in.push_back({base_name, base_fd});
    if (update_fd >= 0) in.push_back({update_name, update_fd});
    int kfd = open(keys.c_str(), O_RDONLY | O_CLOEXEC);
    if (kfd < 0) return fail("cannot read prod.keys");
    in.push_back({"prod.keys", kfd});
    int tfd = title_keys.empty() ? -1 : open(title_keys.c_str(), O_RDONLY | O_CLOEXEC);
    if (tfd >= 0) in.push_back({"title.keys", tfd});
    nxi::Options opt;
    opt.out_dir = data_dir;
    opt.title_id = 0;
    opt.keep_exefs = true;
    opt.cancel = &g_cancel;
    opt.on_progress = [](const nxi::Progress& p) {
        g_done = int(p.done >> 20);
        g_total = int(p.total >> 20);
    };
    std::string err;
    int rc = nxi::run_import(in, opt, err);
    close(kfd);
    if (tfd >= 0) close(tfd);
    if (rc != 0) return fail(err);
    std::string id = build_id(data_dir + "/exefs/main");
    if (id.empty()) return fail("the import wrote no exefs/main");
    return init_spirv_dir(id, base_name, update_name, data_dir);
}

int run_shaders_only(const std::string& /*romfs_data_dir*/, const std::string& main_path, const std::string& data_dir,
                     const std::string& /*work_dir*/, int /*jobs*/) {
    g_cancel = false;
    set_error("");
    std::string id = build_id(main_path);
    if (id.empty()) return fail("cannot read exefs/main");
    return init_spirv_dir(id, "extracted", "extracted", data_dir);
}

int run_dlc(const std::vector<int>& nsp_fds, const std::vector<std::string>& nsp_names, const std::string& keys,
            const std::string& title_keys, const std::string& data_dir, std::vector<int>& imported_indices) {
    g_cancel = false;
    set_error("");
    std::vector<nxi::InputFile> in;
    for (size_t i = 0; i < nsp_fds.size() && i < nsp_names.size(); i++) {
        if (nsp_fds[i] >= 0) in.push_back({nsp_names[i], nsp_fds[i]});
    }
    int kfd = open(keys.c_str(), O_RDONLY | O_CLOEXEC);
    if (kfd < 0) return fail("cannot read prod.keys");
    in.push_back({"prod.keys", kfd});
    int tfd = title_keys.empty() ? -1 : open(title_keys.c_str(), O_RDONLY | O_CLOEXEC);
    if (tfd >= 0) in.push_back({"title.keys", tfd});
    nxi::Options opt;
    opt.out_dir = data_dir;
    opt.title_id = 0;
    opt.cancel = &g_cancel;
    std::string err;
    int rc = nxi::run_import_dlc(in, opt, imported_indices, err);
    close(kfd);
    if (tfd >= 0) close(tfd);
    if (rc != 0) return fail(err);
    return 0;
}

}  // namespace

extern "C" {

JNIEXPORT jint JNICALL Java___PKG_MANGLED___Importer_run(JNIEnv* env, jclass, jint base_fd, jstring base_name,
                                                        jint update_fd, jstring update_name, jstring keys,
                                                        jstring title_keys, jstring data_dir,
                                                        jstring work_dir, jint jobs) {
    return run(base_fd, jstr(env, base_name), update_fd, jstr(env, update_name), jstr(env, keys), jstr(env, title_keys),
               jstr(env, data_dir), jstr(env, work_dir), jobs);
}

JNIEXPORT jint JNICALL Java___PKG_MANGLED___Importer_runShaders(JNIEnv* env, jclass, jstring romfs_data_dir,
                                                               jstring main_path, jstring data_dir,
                                                               jstring work_dir, jint jobs) {
    return run_shaders_only(jstr(env, romfs_data_dir), jstr(env, main_path), jstr(env, data_dir), jstr(env, work_dir),
                            jobs);
}

JNIEXPORT jintArray JNICALL Java___PKG_MANGLED___Importer_runDlc(JNIEnv* env, jclass, jintArray nsp_fds,
                                                              jobjectArray nsp_names, jstring keys,
                                                              jstring title_keys, jstring data_dir) {
    jsize n = nsp_fds ? env->GetArrayLength(nsp_fds) : 0;
    jsize m = nsp_names ? env->GetArrayLength(nsp_names) : 0;
    jsize count = n < m ? n : m;
    std::vector<jint> raw_fds(size_t(count > 0 ? count : 0));
    if (count > 0) env->GetIntArrayRegion(nsp_fds, 0, count, raw_fds.data());
    std::vector<int> fds;
    std::vector<std::string> names;
    fds.reserve(size_t(count > 0 ? count : 0));
    names.reserve(size_t(count > 0 ? count : 0));
    for (jsize i = 0; i < count; i++) {
        auto js = static_cast<jstring>(env->GetObjectArrayElement(nsp_names, i));
        fds.push_back(int(raw_fds[size_t(i)]));
        names.push_back(jstr(env, js));
        env->DeleteLocalRef(js);
    }
    std::vector<int> imported;
    if (run_dlc(fds, names, jstr(env, keys), jstr(env, title_keys), jstr(env, data_dir), imported) != 0) {
        return nullptr;
    }
    jintArray out = env->NewIntArray(jsize(imported.size()));
    if (!out) return nullptr;
    std::vector<jint> jidx(imported.begin(), imported.end());
    if (!jidx.empty()) env->SetIntArrayRegion(out, 0, jsize(jidx.size()), jidx.data());
    return out;
}

JNIEXPORT jintArray JNICALL Java___PKG_MANGLED___Importer_progress(JNIEnv* env, jclass) {
    int v[3] = {g_phase.load(), g_done.load(), g_total.load()};
    jintArray a = env->NewIntArray(3);
    env->SetIntArrayRegion(a, 0, 3, v);
    return a;
}

JNIEXPORT jstring JNICALL Java___PKG_MANGLED___Importer_error(JNIEnv* env, jclass) {
    std::lock_guard lk(g_error_lock);
    return env->NewStringUTF(g_error.c_str());
}

JNIEXPORT void JNICALL Java___PKG_MANGLED___Importer_cancel(JNIEnv*, jclass) { g_cancel = true; }

}  // extern "C"
