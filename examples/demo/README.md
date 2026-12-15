# Follow an answer back to its source

[Set up RAG-PDF](../../README.md#quick-start) with Gemma 4 E2B and Nomic Embed Text. Upload [Orbit Field Notes](Orbit_Field_Notes.pdf), a synthetic three-page document. Wait for indexing, choose **Ask about this document** and ask “How much power did the solar panel produce? Cite the source.”

[The live chat](chat.png) returned 184 watts. Click the numbered citation to open [the highlighted passage on page 1](reader.png). Try “What is the archive identifier?” on page 2 and check Juniper-47 against [the expected facts](expected-facts.json). Wording and citation numbers vary.

For figures, add the [NASA Mars fact sheet](../../README.md#pdf-test-fixtures) after verifying its digest. Use Automatic search with embeddinggemma-2:740m available for pictures. Ask “Which instrument took the pictures for Curiosity’s self-portrait? Answer in one sentence using the caption.” Check the Mars Hand Lens Imager caption on page 3. Click a thumbnail to inspect its original region. Retrieval does not establish that the model examined the pixels.

## Browser captures

These Windows Edge captures use the production web interface and a disposable library. Chat used local Ollama. The other views show application state and generated study material. No deterministic answers appear here.

[Connection screen](connect.png) · [Indexed library](library.png) · [Local models](models.png) · [Study cards](study.png)

![Retrieved NASA figures with page links](figures.png)

Source imagery in the Mars document belongs to the credited NASA mission contributors. See the linked NASA document for credits and usage terms. The synthetic example contains no embedded figures.
