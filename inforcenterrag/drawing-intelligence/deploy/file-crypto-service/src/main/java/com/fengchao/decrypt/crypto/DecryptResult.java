package com.fengchao.decrypt.crypto;

public class DecryptResult {
    private final boolean encrypted;
    private final boolean decrypted;
    private final String sourcePath;
    private final String outputPath;
    private final String kind;
    private final String message;

    public DecryptResult(
            boolean encrypted,
            boolean decrypted,
            String sourcePath,
            String outputPath,
            String kind,
            String message
    ) {
        this.encrypted = encrypted;
        this.decrypted = decrypted;
        this.sourcePath = sourcePath;
        this.outputPath = outputPath;
        this.kind = kind;
        this.message = message;
    }

    public boolean isEncrypted() {
        return encrypted;
    }

    public boolean isDecrypted() {
        return decrypted;
    }

    public String getSourcePath() {
        return sourcePath;
    }

    public String getOutputPath() {
        return outputPath;
    }

    public String getKind() {
        return kind;
    }

    public String getMessage() {
        return message;
    }
}
