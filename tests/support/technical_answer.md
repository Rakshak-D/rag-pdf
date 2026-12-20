## Attention, Bayes and block inverses

Scaled dot-product attention takes queries $Q$, keys $K$ and values $V$ with key width $d_k$ [1]:

$$\mathrm{Attention}(Q,K,V) = \mathrm{softmax}\!\left(\frac{QK^{\top}}{\sqrt{d_k}}\right)V$$

For a partitioned matrix with an invertible block $A$ and Schur complement $S = D - CA^{-1}B$, the inverse is

$$\begin{bmatrix} A & B \\ C & D \end{bmatrix}^{-1} = \begin{bmatrix} A^{-1} + A^{-1}B S^{-1} C A^{-1} & -A^{-1} B S^{-1} \\ -S^{-1} C A^{-1} & S^{-1} \end{bmatrix}$$

Bayes' rule for a parameter $\theta$ given data $\mathcal{D}$:

$$p(\theta \mid \mathcal{D}) = \frac{p(\mathcal{D} \mid \theta)\, p(\theta)}{\int p(\mathcal{D} \mid \theta')\, p(\theta')\, d\theta'}$$

and the Gaussian density, with mean $\mu$ and variance $\sigma^2$, is $\mathcal{N}(x \mid \mu, \sigma^2) = \frac{1}{\sqrt{2\pi\sigma^2}} e^{-\frac{(x-\mu)^2}{2\sigma^2}}$.

Backpropagation through one layer $a = \sigma(Wx + b)$ uses the chain rule:

$$\begin{aligned} \delta^{(l)} &= \left( (W^{(l+1)})^{\top} \delta^{(l+1)} \right) \odot \sigma'(z^{(l)}) \\ \frac{\partial L}{\partial W^{(l)}} &= \delta^{(l)} \, (a^{(l-1)})^{\top} \end{aligned}$$

Steps to remember:

1. Run the forward pass and cache every $z^{(l)}$.
   - Subtract $\max_i z_i$ before exponentiating.
   - Use `float32` unless the range is extreme.
2. Compute the output error $\delta^{(L)} = \nabla_a L \odot \sigma'(z^{(L)})$.
3. Walk backwards, reusing the cached values:
   1. Multiply by the transposed weights.
   2. Multiply element-wise by the derivative.

```python
import numpy as np

def attention(Q, K, V):
    scores = Q @ K.T / np.sqrt(K.shape[-1])
    scores -= scores.max(axis=-1, keepdims=True)  # stability
    weights = np.exp(scores)
    weights /= weights.sum(axis=-1, keepdims=True)
    return weights @ V
```

| Layer | Parameters | Memory at 32-bit | Notes on training stability at scale | Reference |
|---|---|---|---|---|
| Embedding | 50,257 × 768 | 154 MB | Sparse updates help a great deal | [1] |
| Attention | 4 × 768² | 9.4 MB | Scale the scores by $1/\sqrt{d_k}$ | [1] |
| tokenizer_configuration_identifier_version_2026_final | 1.2e6 | 4.8 MB | Identifier is one long unbroken name | [1] |

A panel at $5 per watt is a different use of the dollar sign. The reference is https://example.org/a/very/long/path/that/keeps/going/and/going/without/any/natural/break/points/at/all?query=string&another=parameter#fragment and it must wrap.
