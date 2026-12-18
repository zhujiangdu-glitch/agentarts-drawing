package com.fengchao.decrypt.crypto;

import com.fengchao.decrypt.config.DecryptProperties;
import org.springframework.stereotype.Service;
import org.springframework.web.multipart.MultipartFile;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Locale;
import java.util.UUID;

@Service
public class DecryptService {

    private final FileCryptoBackend backend;
    private final DecryptProperties props;

    public DecryptService(FileCryptoBackend backend, DecryptProperties props) {
        this.backend = backend;
        this.props = props;
    }

    public FileCryptoBackend backend() {
        return backend;
    }

    public InspectResult inspectPath(String path) throws Exception {
        Path file = requireExistingFile(path);
        return backend.inspect(file);
    }

    public DecryptResult decryptPath(String sourcePath, String outputPath) throws Exception {
        Path source = requireExistingFile(sourcePath);
        Path output = resolveOutput(source, outputPath);
        return backend.decryptTo(source, output);
    }

    public InspectResult inspectUpload(MultipartFile file) throws Exception {
        Path saved = saveUpload(file);
        return backend.inspect(saved);
    }

    public DecryptResult decryptUpload(MultipartFile file, String outputPath) throws Exception {
        Path saved = saveUpload(file);
        Path output = resolveOutput(saved, outputPath);
        return backend.decryptTo(saved, output);
    }

    private Path requireExistingFile(String path) {
        if (path == null || path.isBlank()) {
            throw new IllegalArgumentException("path 不能为空");
        }
        Path file = Path.of(path).toAbsolutePath().normalize();
        if (!Files.isRegularFile(file)) {
            throw new IllegalArgumentException("文件不存在: " + file);
        }
        return file;
    }

    private Path resolveOutput(Path source, String outputPath) throws Exception {
        if (outputPath != null && !outputPath.isBlank()) {
            Path out = Path.of(outputPath).toAbsolutePath().normalize();
            Files.createDirectories(out.getParent() == null ? Path.of(".") : out.getParent());
            return out;
        }
        String name = source.getFileName().toString();
        String lower = name.toLowerCase(Locale.ROOT);
        if (lower.endsWith(".cdgenc")) {
            name = name.substring(0, name.length() - ".cdgenc".length());
        } else if (lower.endsWith(".encrypted")) {
            name = name.substring(0, name.length() - ".encrypted".length());
        }
        Path dir = Path.of(props.getOutputDir(), UUID.randomUUID().toString().replace("-", "").substring(0, 12));
        Files.createDirectories(dir);
        return dir.resolve(name);
    }

    private Path saveUpload(MultipartFile file) throws Exception {
        if (file == null || file.isEmpty()) {
            throw new IllegalArgumentException("上传文件为空");
        }
        String original = file.getOriginalFilename();
        if (original == null || original.isBlank()) {
            original = "upload.bin";
        }
        original = Path.of(original).getFileName().toString();
        Path dir = Path.of(props.getUploadDir(), UUID.randomUUID().toString().replace("-", "").substring(0, 12));
        Files.createDirectories(dir);
        Path target = dir.resolve(original);
        file.transferTo(target);
        return target;
    }
}
