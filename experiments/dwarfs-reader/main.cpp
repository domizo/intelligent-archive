#include <algorithm>
#include <cerrno>
#include <charconv>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <dwarfs/logger.h>
#include <dwarfs/os_access_generic.h>
#include <dwarfs/reader/filesystem_options.h>
#include <dwarfs/reader/filesystem_v2.h>
#include <dwarfs/vfs_stat.h>
#include <nlohmann/json.hpp>

namespace {

using Reader = dwarfs::reader::filesystem_v2;
using Inode = dwarfs::reader::inode_view;
using Json = nlohmann::json;

constexpr auto max_image_bytes = 256ULL << 20;
constexpr auto max_file_bytes = 8ULL << 30;
constexpr auto max_range_bytes = 16ULL << 20;
constexpr auto max_block_bytes = 16ULL << 20;
constexpr std::size_t max_entries = 8192;
constexpr std::size_t max_path_bytes = 4096;
constexpr std::size_t max_path_components = 128;
constexpr std::size_t max_list_path_bytes = 4 << 20;

[[noreturn]] void system_failure(char const* operation) {
  throw std::system_error(errno, std::generic_category(), operation);
}

class Image {
 public:
  explicit Image(char const* path)
      : fd_(::open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)) {
    if (fd_ < 0) {
      system_failure("open image");
    }
  }

  ~Image() { ::close(fd_); }
  Image(Image const&) = delete;
  Image& operator=(Image const&) = delete;

  struct stat stat() const {
    struct stat value{};
    if (::fstat(fd_, &value) != 0) {
      system_failure("inspect image descriptor");
    }
    return value;
  }

  std::filesystem::path descriptor_path() const {
#ifdef __APPLE__
    return "/dev/fd/" + std::to_string(fd_);
#else
    return "/proc/self/fd/" + std::to_string(fd_);
#endif
  }

 private:
  int fd_;
};

bool same_time(timespec left, timespec right) {
  return left.tv_sec == right.tv_sec && left.tv_nsec == right.tv_nsec;
}

bool same_image(struct stat const& before, struct stat const& after) {
#ifdef __APPLE__
  bool same_times = same_time(before.st_mtimespec, after.st_mtimespec) &&
                    same_time(before.st_ctimespec, after.st_ctimespec);
#else
  bool same_times = same_time(before.st_mtim, after.st_mtim) &&
                    same_time(before.st_ctim, after.st_ctim);
#endif
  return same_times && before.st_dev == after.st_dev &&
         before.st_ino == after.st_ino && before.st_size == after.st_size;
}

void validate_component(std::string_view component) {
  if (component.empty() || component.size() > 255 || component == "." ||
      component == ".." || component.find_first_of("/\\:") != component.npos ||
      std::ranges::any_of(component, [](unsigned char byte) {
        return byte < 0x20 || byte == 0x7f;
      })) {
    throw std::runtime_error("invalid relative path component");
  }
}

std::uint64_t number(std::string_view text) {
  std::uint64_t value = 0;
  auto end = text.data() + text.size();
  auto result = std::from_chars(text.data(), end, value);
  if (result.ec != std::errc{} || result.ptr != end) {
    throw std::runtime_error("invalid decimal offset or length");
  }
  return value;
}

Inode find_file(Reader const& reader, std::string_view path) {
  if (path.size() > max_path_bytes) {
    throw std::runtime_error("entry path exceeds 4096 bytes");
  }
  auto inode = reader.root().inode();
  for (std::size_t depth = 1;; ++depth) {
    if (depth > max_path_components) {
      throw std::runtime_error("entry path is too deep");
    }
    auto slash = path.find('/');
    auto name = path.substr(0, slash);
    validate_component(name);
    if (!inode.is_directory() || inode.inode_num() > std::numeric_limits<int>::max()) {
      throw std::runtime_error("entry parent is not a directory");
    }
    auto entry = reader.find(static_cast<int>(inode.inode_num()), name);
    if (!entry || entry->name() != name) {
      throw std::runtime_error("entry does not exist");
    }
    inode = entry->inode();
    if (slash == path.npos) {
      break;
    }
    path.remove_prefix(slash + 1);
  }
  if (!inode.is_regular_file()) {
    throw std::runtime_error("only regular files support range reads");
  }
  return inode;
}

std::string range(Reader const& reader, std::string_view path,
                  std::uint64_t offset, std::uint64_t length) {
  if (length > max_range_bytes) {
    throw std::runtime_error("range exceeds 16 MiB");
  }
  auto inode = find_file(reader, path);
  auto size = reader.getattr(inode).size();
  if (size < 0 || offset > static_cast<std::uint64_t>(size) ||
      length > static_cast<std::uint64_t>(size) - offset) {
    throw std::runtime_error("range outside the original file");
  }
  if (!length) {
    return {};
  }
  auto handle = reader.open(inode);
  if (handle < 0) {
    throw std::runtime_error("reader could not open original");
  }
  auto data = reader.read_string(static_cast<std::uint32_t>(handle),
                                 static_cast<std::size_t>(length),
                                 static_cast<dwarfs::file_off_t>(offset));
  if (data.size() != length) {
    throw std::runtime_error("short read from DwarFS");
  }
  return data;
}

void append_directory(Reader const& reader, Inode const& inode,
                      std::string const& parent, std::size_t depth,
                      Json& entries, std::size_t& path_bytes) {
  auto directory = reader.opendir(inode);
  if (!directory) {
    throw std::runtime_error("reader could not open directory");
  }
  auto count = reader.dirsize(*directory);
  if (count > max_entries + 2) {
    throw std::runtime_error("directory entry budget exceeded");
  }
  for (std::size_t index = 0; index < count; ++index) {
    auto entry = reader.readdir(*directory, index);
    if (!entry) {
      throw std::runtime_error("reader could not enumerate directory entry");
    }
    auto name = entry->name();
    if (name == "." || name == "..") {
      continue;
    }
    validate_component(name);
    auto path = parent.empty() ? name : parent + "/" + name;
    path_bytes += path.size();
    if (depth > max_path_components || entries.size() >= max_entries ||
        path.size() > max_path_bytes || path_bytes > max_list_path_bytes) {
      throw std::runtime_error("directory listing budget exceeded");
    }
    auto child = entry->inode();
    bool directory_entry = child.is_directory();
    bool file_entry = child.is_regular_file();
    auto kind = directory_entry ? "directory" : (file_entry ? "file" : "unsupported");
    auto size = file_entry ? reader.getattr(child).size() : 0;
    if (size < 0 || static_cast<std::uint64_t>(size) > max_file_bytes) {
      throw std::runtime_error("invalid original file size");
    }
    entries.push_back({{"path", path}, {"kind", kind}, {"size", size},
                       {"inode", child.inode_num()}});
    if (directory_entry) {
      append_directory(reader, child, path, depth + 1, entries, path_bytes);
    }
  }
}

Json listing(Reader const& reader) {
  auto entries = Json::array();
  std::size_t path_bytes = 0;
  append_directory(reader, reader.root().inode(), {}, 1, entries, path_bytes);
  std::sort(entries.begin(), entries.end(), [](Json const& left, Json const& right) {
    return left.at("path").get_ref<std::string const&>() <
           right.at("path").get_ref<std::string const&>();
  });
  return entries;
}

std::string json_response(Reader const& reader, std::string_view command) {
  auto version = reader.version();
  Json response{{"schema_version", 1}, {"format", "dwarfs"},
                {"format_version", std::to_string(version.major) + "." +
                                   std::to_string(version.minor)}};
  if (command == "list") {
    response["entries"] = listing(reader);
  } else {
    if (reader.check(dwarfs::reader::filesystem_check_level::FULL, 1) != 0) {
      throw std::runtime_error("DwarFS full verification failed");
    }
    response["verified"] = "full";
  }
  return response.dump() + "\n";
}

int run(int argc, char** argv) {
  constexpr auto usage = "Usage: aiarc-dwarfs list|verify IMAGE\n"
                         "       aiarc-dwarfs read IMAGE PATH OFFSET LENGTH\n";
  if (argc == 2 && std::string_view(argv[1]) == "--help") {
    std::cout << usage;
    return 0;
  }
  auto command = argc > 1 ? std::string_view(argv[1]) : std::string_view();
  if (!((argc == 3 && (command == "list" || command == "verify")) ||
        (argc == 6 && command == "read"))) {
    std::cerr << usage;
    return 2;
  }
  Image image(argv[2]);
  auto before = image.stat();
  if (!S_ISREG(before.st_mode) || before.st_size <= 0 ||
      static_cast<std::uint64_t>(before.st_size) > max_image_bytes) {
    throw std::runtime_error("expected a regular DwarFS image of at most 256 MiB");
  }
  if (::setenv("DWARFS_IOLAYER_OPTS", "open_mode=read", 1) != 0) {
    system_failure("select DwarFS positional input mode");
  }
  dwarfs::os_access_generic os(std::cerr);
  dwarfs::stream_logger logger(std::cerr, os);
  auto source = os.open_file(image.descriptor_path());
  if (source.supports_raw_bytes() || source.size() != before.st_size) {
    throw std::runtime_error("expected a bounded DwarFS positional input view");
  }
  dwarfs::reader::filesystem_options options;
  options.image_size = before.st_size;
  options.metadata.check_consistency = true;
  options.metadata.readonly = true;
  options.block_cache.max_bytes = max_range_bytes;
  options.block_cache.num_workers = 1;
  Reader reader(logger, os, source, options);
  dwarfs::vfs_stat metadata{};
  reader.statvfs(&metadata);
  if (!reader.block_size() || reader.block_size() > max_block_bytes ||
      metadata.files > max_entries || metadata.total_fs_size > max_file_bytes) {
    throw std::runtime_error("DwarFS metadata exceeds reader budgets");
  }
  auto output = command == "read" ? range(reader, argv[3], number(argv[4]), number(argv[5]))
                                  : json_response(reader, command);
  if (!same_image(before, image.stat())) {
    throw std::runtime_error("opened DwarFS image changed during use");
  }
  std::cout.write(output.data(), static_cast<std::streamsize>(output.size()));
  std::cout.flush();
  return std::cout ? 0 : 1;
}

} // namespace

int main(int argc, char** argv) {
  try {
    return run(argc, argv);
  } catch (std::exception const& error) {
    std::cerr << "aiarc-dwarfs: " << error.what() << '\n';
    return 1;
  }
}
