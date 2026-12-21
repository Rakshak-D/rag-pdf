package app.ragpdf;

import java.util.List;

/** No device or provider required. */
public final class EvidenceTest {
    @org.junit.Test public void alignClaims() {
        String ridge="At noon, the ridge array produced 184 watts.";
        String valley="The valley array reached 162 watts at noon.";
        String answer="The survey recorded 184 watts at noon.";
        List<String> titles=List.of("Ridge solar survey.pdf","Valley solar survey.pdf");
        assert Evidence.support(answer,ridge,0,titles).equals(ridge);
        assert Evidence.support(answer,valley,1,titles).isEmpty();
        assert Evidence.support("Valley recorded 184 watts.",ridge,0,titles).isEmpty();
        assert Evidence.support("Ridge recorded 184 kW.",ridge,0,titles).isEmpty();
        assert Evidence.support("Ridge recorded 84 watts.",ridge,0,titles).isEmpty();
        String both="Ridge produced 184 W and Valley produced 162 watts.";
        assert Evidence.support(both,ridge,0,titles).equals(ridge);
        assert Evidence.support(both,valley,1,titles).equals(valley);
        assert Evidence.support("No evidence.",ridge,0,titles).isEmpty();
        assert Evidence.support(answer,"Output at noon",0,titles).isEmpty();
        assert !Evidence.terms("What was produced at noon?").contains("at");
        assert Evidence.terms("ಸೌರ ವಿದ್ಯುತ್").contains("ಸೌರ");
        assert Evidence.terms("ﬂow inter-\nnational").containsAll(List.of("flow","international"));
        assert !Evidence.precise("at");
        assert !Evidence.precise("a");
    }
}
