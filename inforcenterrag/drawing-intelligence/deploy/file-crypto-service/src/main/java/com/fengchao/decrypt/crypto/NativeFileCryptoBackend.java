package com.fengchao.decrypt.crypto;

import com.fengchao.decrypt.config.DecryptProperties;
import com.fengchao.decrypt.jna.EstEncryptFile900Linux;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 真实 EST Linux SO 后端。路径解密会改写目标文件，因此先复制到 output 再解密副本。
 */
public class NativeFileCryptoBackend implements FileCryptoBackend {

    private static final Logger log = LoggerFactory.getLogger(NativeFileCryptoBackend.class);

    private final DecryptProperties props;
    private final EstEncryptFile900Linux api;
    private final AtomicBoolean ready = new AtomicBoolean(false);
    private volatile String readyMessage = "not initialized";

    public NativeFileCryptoBackend(DecryptProperties props) {
        this.props = props;
        this.api = new EstEncryptFile900Linux(props.getLibraryPath());
        log.info("loaded EST library: {}", props.getLibraryPath());
    }

    @Override
    public String mode() {
        return "native";
    }

    @Override
    public boolean ready() {
        return ready.get();
    }

    @Override
    public String readyMessage() {
        return readyMessage;
    }

    @Override
    public synchronized void initKeys() throws Exception {
        if (props.getSecServerUrl() == null || props.getSecServerUrl().isBlank()) {
            throw new IllegalStateException("fengchao.decrypt.sec-server-url 未配置");
        }
        if (props.getClientIp() == null || props.getClientIp().isBlank()) {
            throw new IllegalStateException("fengchao.decrypt.client-ip 未配置");
        }
        int keyRc = api.EstReqServerKey(props.getSecServerUrl(), props.getClientIp());
        if (keyRc != 1) {
            ready.set(false);
            readyMessage = "EstReqServerKey failed, code=" + keyRc;
            throw new IllegalStateException(readyMessage);
        }
        int initRc = api.EstInitKeys();
        if (initRc != 1) {
            ready.set(false);
            readyMessage = "EstInitKeys failed, code=" + initRc;
            throw new IllegalStateException(readyMessage);
        }
        ready.set(true);
        readyMessage = "native keys initialized";
        log.info("EST keys initialized via {}", props.getSecServerUrl());
    }

    @Override
    public InspectResult inspect(Path file) throws Exception {
        ensureReady();
        String abs = file.toAbsolutePath().toString();
        long size = Files.size(file);
        int isEnc = api.EstIsEncryptLockFile(abs);
        if (isEnc == 1) {
            byte[] head = readHead(file, Math.min(size, 64 * 1024L));
            String kind = "encrypted";
            if (head.length > 0) {
                if (api.EstIsEncryptBuffer900(head) == 1) {
                    kind = "cdg900";
                } else if (api.EstIsEncryptBuffer820(head) == 1) {
                    kind = "cdg820";
                }
            }
            return new InspectResult(true, kind, abs, size);
        }
        return new InspectResult(false, "plain", abs, size);
    }

    @Override
    public DecryptResult decryptTo(Path source, Path output) throws Exception {
        ensureReady();
        Files.createDirectories(output.getParent());
        InspectResult insp = inspect(source);
        Files.copy(source, output, StandardCopyOption.REPLACE_EXISTING);
        String outAbs = output.toAbsolutePath().toString();
        String srcAbs = source.toAbsolutePath().toString();
        if (!insp.isEncrypted()) {
            return new DecryptResult(false, false, srcAbs, outAbs, insp.getKind(), "非密文，已原样复制");
        }
        int rc = api.EstDecryptLockFile(outAbs);
        if (rc != 1) {
            throw new IllegalStateException("EstDecryptLockFile failed, code=" + rc + ", file=" + outAbs);
        }
        return new DecryptResult(true, true, srcAbs, outAbs, insp.getKind(), "解密成功");
    }

    private void ensureReady() {
        if (!ready.get()) {
            throw new IllegalStateException("native backend not ready: " + readyMessage);
        }
    }

    private static byte[] readHead(Path file, long max) throws Exception {
        long size = Files.size(file);
        int n = (int) Math.min(size, max);
        if (n <= 0) {
            return new byte[0];
        }
        byte[] all = Files.readAllBytes(file);
        if (all.length <= n) {
            return all;
        }
        byte[] head = new byte[n];
        System.arraycopy(all, 0, head, 0, n);
        return head;
    }
}
