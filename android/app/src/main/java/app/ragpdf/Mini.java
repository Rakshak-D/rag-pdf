package app.ragpdf;

import ai.onnxruntime.*;
import java.io.*;
import java.net.URL;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.text.Normalizer;
import java.util.*;
import java.util.regex.*;
import javax.net.ssl.HttpsURLConnection;

/** Same weights and mean pooling as the desktop compact model. No network on load. */
final class Mini implements AutoCloseable {
    static final String MODEL = "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1";
    private static final String VOCAB = "07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3";
    private static final Pattern WORD = Pattern.compile("[\\p{L}\\p{N}]+|[^\\s\\p{L}\\p{N}]");
    private final Map<String,Integer> ids = new HashMap<>();
    private final OrtEnvironment env = OrtEnvironment.getEnvironment();
    private final OrtSession session;

    private static boolean verified(File file,String expected,int size) throws Exception {
        if (file.length()!=size) return false;
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new FileInputStream(file)) {
            byte[] bytes = new byte[65536];
            for (int n;(n=in.read(bytes))!=-1;) sha.update(bytes,0,n);
        }
        return String.format(Locale.ROOT,"%064x",new java.math.BigInteger(1,sha.digest())).equals(expected);
    }

    private static void ensure(File file,String path,String hash,int size,boolean install) throws Exception {
        if (verified(file,hash,size)) return;
        if (!install) throw new IOException();
        URL url = new URL("https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9/"+path);
        for (int i=0;i<6;i++) {
            String host = url.getHost();
            if (!url.getProtocol().equals("https") || !(host.equals("huggingface.co") ||
                host.endsWith(".huggingface.co") || host.endsWith(".hf.co"))) throw new IOException();
            HttpsURLConnection c = (HttpsURLConnection)url.openConnection();
            File tmp = new File(file.getPath()+".part");
            try {
                c.setInstanceFollowRedirects(false);
                c.setConnectTimeout(15000);
                c.setReadTimeout(30000);
                int code = c.getResponseCode();
                if (code>=300 && code<400) { url = new URL(url,c.getHeaderField("Location")); continue; }
                if (code!=200) throw new IOException();
                try (InputStream in = c.getInputStream(); FileOutputStream out = new FileOutputStream(tmp)) {
                    byte[] bytes = new byte[65536];
                    int total=0;
                    for (int n;(n=in.read(bytes))!=-1;) {
                        if ((total+=n)>size) throw new IOException();
                        out.write(bytes,0,n);
                    }
                }
                if (!verified(tmp,hash,size) || !tmp.renameTo(file)) throw new IOException();
                return;
            } finally { c.disconnect(); tmp.delete(); }
        }
        throw new IOException();
    }

    Mini(File dir,boolean install) throws Exception {
        File model = new File(dir,"mini.onnx"), vocab = new File(dir,"vocab.txt");
        ensure(vocab,"vocab.txt",VOCAB,231508,install);
        ensure(model,"onnx/model_quantized.onnx",MODEL,22972370,install);
        int index=0;
        for (String line : Files.readAllLines(vocab.toPath())) ids.put(line,index++);
        try (OrtSession.SessionOptions options = new OrtSession.SessionOptions()) {
            options.setIntraOpNumThreads(2);
            options.setInterOpNumThreads(1);
            session = env.createSession(model.getPath(),options);
        }
    }

    private long[][] tokenize(String text) {
        String normalized = Normalizer.normalize(text.toLowerCase(Locale.ROOT),Normalizer.Form.NFD).replaceAll("\\p{Mn}","");
        Matcher words = WORD.matcher(normalized);
        long[] sequence = new long[256];
        sequence[0]=101;
        int n=1;
        while (n<255 && words.find()) {
            String word = words.group();
            int before=n, start=0;
            while (start<word.length() && n<255) {
                int end=Math.min(word.length(),start+100);
                Integer id=null;
                while (end>start && (id=ids.get((start==0?"":"##")+word.substring(start,end)))==null) end--;
                if (id==null) { n=before; sequence[n++]=100; break; }
                sequence[n++]=id;
                start=end;
            }
        }
        sequence[n++]=102;
        return new long[][]{Arrays.copyOf(sequence,n)};
    }

    float[] embed(String text) throws Exception {
        long[][] sequence = tokenize(text);
        long[][] mask = new long[1][sequence[0].length];
        Arrays.fill(mask[0],1L);
        try (OnnxTensor tokens = OnnxTensor.createTensor(env,sequence);
             OnnxTensor attention = OnnxTensor.createTensor(env,mask);
             OnnxTensor types = OnnxTensor.createTensor(env,new long[1][mask[0].length]);
             OrtSession.Result result = session.run(Map.of("input_ids",tokens,"attention_mask",attention,"token_type_ids",types))) {
            float[] vector = new float[384];
            for (float[] token : ((float[][][])result.get(0).getValue())[0])
                for (int j=0;j<vector.length;j++) vector[j]+=token[j];
            return vector;
        }
    }

    public void close() throws OrtException { session.close(); }
}
