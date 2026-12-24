// MathLive inserts the selection at #0 and creates editable slots at #?.
export const templates = {
  "Cơ bản": [
    ["Phân số", "\\frac{#0}{#?}"], ["Căn bậc hai", "\\sqrt{#0}"], ["Căn bậc n", "\\sqrt[#?]{#0}"],
    ["Lũy thừa", "#0^{#?}"], ["Chỉ số dưới", "#0_{#?}"], ["Trị tuyệt đối", "\\left|#0\\right|"],
    ["Ngoặc", "\\left(#0\\right)"], "\\pm", "\\times", "\\div", "\\cdot", "\\le", "\\ge", "\\ne", "\\approx", "\\infty"
  ],
  "Giải tích": [
    ["Đạo hàm", "\\frac{d#0}{d#?}"], ["Đạo hàm riêng", "\\frac{\\partial #0}{\\partial #?}"],
    ["Tích phân", "\\int #0\\,d#?"], ["Tích phân xác định", "\\int_{#?}^{#?}#0\\,d#?"],
    ["Tích phân kép", "\\iint_{#?}#0\\,dA"], ["Giới hạn", "\\lim_{#?\\to #?}#0"],
    ["Tổng", "\\sum_{#?}^{#?}#0"], ["Tích", "\\prod_{#?}^{#?}#0"],
    "\\partial", "\\nabla", "\\infty", "\\to", "\\Delta"
  ],
  "Đại số": [
    "\\in", "\\notin", "\\subseteq", "\\cup", "\\cap", "\\emptyset", "\\forall", "\\exists",
    "\\Rightarrow", "\\Leftrightarrow", "\\mathbb{R}", "\\mathbb{N}", "\\mathbb{Z}",
    ["Vectơ", "\\vec{#0}"], ["Logarit", "\\log_{#?}#0"], "\\ln", "\\sin", "\\cos", "\\tan"
  ],
  "Ma trận": [
    ["Ma trận 2 × 2", "\\begin{pmatrix}#?&#?\\\\#?&#?\\end{pmatrix}"],
    ["Ma trận 3 × 3", "\\begin{bmatrix}#?&#?&#?\\\\#?&#?&#?\\\\#?&#?&#?\\end{bmatrix}"],
    ["Định thức", "\\begin{vmatrix}#?&#?\\\\#?&#?\\end{vmatrix}"],
    ["Vectơ cột", "\\begin{pmatrix}#?\\\\#?\\\\#?\\end{pmatrix}"],
    ["Hệ phương trình", "\\begin{cases}#?&#?\\\\#?&#?\\end{cases}"],
    "\\dots", "\\vdots", "\\ddots"
  ],
  "Hy Lạp": "alpha beta gamma delta epsilon varepsilon zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Phi Psi Omega".split(" ").map(s => "\\" + s)
};
