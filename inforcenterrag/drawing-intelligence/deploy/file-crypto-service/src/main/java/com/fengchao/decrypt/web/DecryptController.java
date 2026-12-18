package com.fengchao.decrypt.web;

import com.fengchao.decrypt.crypto.DecryptResult;
import com.fengchao.decrypt.crypto.DecryptService;
import com.fengchao.decrypt.crypto.FileCryptoBackend;
import com.fengchao.decrypt.crypto.InspectResult;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import java.util.LinkedHashMap;
import java.util.Map;

@RestController
@RequestMapping
public class DecryptController {

    private static final Logger log = LoggerFactory.getLogger(DecryptController.class);

    private final DecryptService service;

    public DecryptController(DecryptService service) {
        this.service = service;
    }

    @GetMapping("/health")
    public Map<String, Object> health() {
        FileCryptoBackend b = service.backend();
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("status", "UP");
        m.put("mode", b.mode());
        m.put("ready", b.ready());
        return m;
    }

    @GetMapping("/v1/ready")
    public ResponseEntity<Map<String, Object>> ready() {
        FileCryptoBackend b = service.backend();
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("mode", b.mode());
        m.put("ready", b.ready());
        m.put("message", b.readyMessage());
        return b.ready() ? ResponseEntity.ok(m) : ResponseEntity.status(503).body(m);
    }

    @PostMapping("/v1/init")
    public Map<String, Object> init() throws Exception {
        long t0 = System.nanoTime();
        service.backend().initKeys();
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        log.info("file-crypto init done mode={} elapsed_ms={}", service.backend().mode(), ms);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("ok", true);
        m.put("mode", service.backend().mode());
        m.put("message", service.backend().readyMessage());
        m.put("elapsed_ms", ms);
        return m;
    }

    @PostMapping("/v1/inspect")
    public Map<String, Object> inspect(
            @RequestParam(value = "path", required = false) String path,
            @RequestParam(value = "file", required = false) MultipartFile file
    ) throws Exception {
        long t0 = System.nanoTime();
        InspectResult r;
        if (file != null && !file.isEmpty()) {
            r = service.inspectUpload(file);
        } else {
            r = service.inspectPath(path);
        }
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        log.info(
                "file-crypto inspect path={} encrypted={} kind={} size={} elapsed_ms={}",
                r.getPath(),
                r.isEncrypted(),
                r.getKind(),
                r.getSizeBytes(),
                ms
        );
        Map<String, Object> body = inspectBody(r);
        body.put("elapsed_ms", ms);
        return body;
    }

    @PostMapping(value = "/v1/decrypt", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public Map<String, Object> decryptMultipart(
            @RequestParam(value = "path", required = false) String path,
            @RequestParam(value = "file", required = false) MultipartFile file,
            @RequestParam(value = "output_path", required = false) String outputPath
    ) throws Exception {
        return decryptTimed(path, file, outputPath);
    }

    @PostMapping(value = "/v1/decrypt", consumes = MediaType.APPLICATION_FORM_URLENCODED_VALUE)
    public Map<String, Object> decryptForm(
            @RequestParam("path") String path,
            @RequestParam(value = "output_path", required = false) String outputPath
    ) throws Exception {
        return decryptTimed(path, null, outputPath);
    }

    @PostMapping(value = "/v1/decrypt", consumes = MediaType.APPLICATION_JSON_VALUE)
    public Map<String, Object> decryptJson(@org.springframework.web.bind.annotation.RequestBody Map<String, String> body)
            throws Exception {
        return decryptTimed(body.get("path"), null, body.get("output_path"));
    }

    private Map<String, Object> decryptTimed(String path, MultipartFile file, String outputPath) throws Exception {
        long t0 = System.nanoTime();
        DecryptResult r;
        if (file != null && !file.isEmpty()) {
            r = service.decryptUpload(file, outputPath);
        } else {
            r = service.decryptPath(path, outputPath);
        }
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        log.info(
                "file-crypto decrypt source={} output={} encrypted={} decrypted={} kind={} elapsed_ms={} msg={}",
                r.getSourcePath(),
                r.getOutputPath(),
                r.isEncrypted(),
                r.isDecrypted(),
                r.getKind(),
                ms,
                r.getMessage()
        );
        Map<String, Object> body = decryptBody(r);
        body.put("elapsed_ms", ms);
        return body;
    }

    private static Map<String, Object> inspectBody(InspectResult r) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("encrypted", r.isEncrypted());
        m.put("kind", r.getKind());
        m.put("path", r.getPath());
        m.put("size_bytes", r.getSizeBytes());
        return m;
    }

    private static Map<String, Object> decryptBody(DecryptResult r) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("encrypted", r.isEncrypted());
        m.put("decrypted", r.isDecrypted());
        m.put("kind", r.getKind());
        m.put("source_path", r.getSourcePath());
        m.put("output_path", r.getOutputPath());
        m.put("message", r.getMessage());
        return m;
    }
}
