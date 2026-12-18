package com.fengchao.decrypt.crypto;

import java.nio.file.Path;

public class InspectResult {
    private final boolean encrypted;
    private final String kind;
    private final String path;
    private final long sizeBytes;

    public InspectResult(boolean encrypted, String kind, String path, long sizeBytes) {
        this.encrypted = encrypted;
        this.kind = kind;
        this.path = path;
        this.sizeBytes = sizeBytes;
    }

    public boolean isEncrypted() {
        return encrypted;
    }

    public String getKind() {
        return kind;
    }

    public String getPath() {
        return path;
    }

    public long getSizeBytes() {
        return sizeBytes;
    }
}
