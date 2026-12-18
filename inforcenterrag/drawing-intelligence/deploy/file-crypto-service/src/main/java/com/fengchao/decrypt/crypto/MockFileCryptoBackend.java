package com.fengchao.decrypt.crypto;

import org.springframework.stereotype.Component;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;

/**
 * 无 SO/中间件时的联调后端：不改内容，仅复制；带 .cdgenc / .encrypted 后缀视为「模拟密文」。
 */
@Component
public class MockFileCryptoBackend implements FileCryptoBackend {

    @Override
    public String mode() {
        return "mock";
    }

    @Override
    public boolean ready() {
        return true;
    }

    @Override
    public String readyMessage() {
        return "mock backend ready（未调用真实 EST SO）";
    }

    @Override
    public void initKeys() {
        // no-op
    }

    @Override
    public InspectResult inspect(Path file) throws Exception {
        long size = Files.size(file);
        String name = file.getFileName().toString().toLowerCase();
        boolean enc = name.endsWith(".cdgenc") || name.endsWith(".encrypted") || name.contains(".enc.");
        String kind = enc ? "mock-encrypted" : "plain";
        return new InspectResult(enc, kind, file.toAbsolutePath().toString(), size);
    }

    @Override
    public DecryptResult decryptTo(Path source, Path output) throws Exception {
        Files.createDirectories(output.getParent());
        InspectResult insp = inspect(source);
        Files.copy(source, output, StandardCopyOption.REPLACE_EXISTING);
        if (!insp.isEncrypted()) {
            return new DecryptResult(
                    false,
                    false,
                    source.toAbsolutePath().toString(),
                    output.toAbsolutePath().toString(),
                    insp.getKind(),
                    "非密文，已原样复制到输出路径"
            );
        }
        // 模拟解密：去掉 .cdgenc / .encrypted 语义，内容仍是原字节（仅验证链路）
        return new DecryptResult(
                true,
                true,
                source.toAbsolutePath().toString(),
                output.toAbsolutePath().toString(),
                insp.getKind(),
                "mock 解密成功（内容为原样复制，仅用于链路自测）"
        );
    }
}
