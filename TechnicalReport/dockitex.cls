\NeedsTeXFormat{LaTeX2e}
\ProvidesClass{dockitex}[2026/11/29 Modular Professional Document Class]

\LoadClass[11pt, a4paper]{report}

% --- Pacchetti Base e Tipografia ---
\RequirePackage[utf8]{inputenc}
\RequirePackage[T1]{fontenc}
\RequirePackage[italian]{babel}
\RequirePackage[margin=2.4cm, headheight=24pt, headsep=8pt, footskip=16pt]{geometry}
\RequirePackage{lmodern}
\RequirePackage{microtype}
\RequirePackage[parfill]{parskip}
\RequirePackage{etoolbox}
\linespread{1.08}

% --- Pacchetti per tabella dei Tools ---
\RequirePackage{array}
\RequirePackage{longtable}
\RequirePackage{pifont}

\DeclareFontFamily{\encodingdefault}{\ttdefault}{\hyphenchar\font=`\-}
\sloppy

% --- Pacchetti Grafica, Tabelle e Layout ---
\RequirePackage{amsmath}
\RequirePackage{amssymb}
\RequirePackage{graphicx}
\RequirePackage{booktabs}
\RequirePackage{tabularx}
\RequirePackage{array}
\RequirePackage{colortbl}
\RequirePackage{xurl}
\RequirePackage{seqsplit}
\RequirePackage{enumitem}
\RequirePackage{xcolor}
\RequirePackage{titlesec}
\RequirePackage{fancyhdr}
\RequirePackage{caption}
\RequirePackage[hidelinks]{hyperref}

\AtBeginEnvironment{tabularx}{%
    \setlength{\parskip}{0pt}%
    \emergencystretch=\maxdimen%
    \tolerance=9999%
    \hbadness=10000%
}

% --- Profondità numerazione e indice (fino a \subsubsection) ---
\setcounter{secnumdepth}{3}
\setcounter{tocdepth}{3}

% --- Palette Default / Fallback (Neutro Grafite - sovrascrivibile dai temi) ---
\definecolor{primarycolor}{RGB}{55, 65, 81}       % Colore principale
\definecolor{secondarycolor}{RGB}{17, 24, 39}     % Colore scuro ad alto contrasto
\definecolor{accentcolor}{RGB}{107, 114, 128}     % Colore d'accento
\definecolor{lightbg}{RGB}{243, 244, 246}         % Sfondo tenue
\definecolor{mutedgray}{RGB}{107, 114, 128}       % Testo attenuato header/footer
\definecolor{rulegray}{RGB}{209, 213, 219}        % Linee divisorie

% --- Colori Semantici Standard ---
\definecolor{passgreen}{RGB}{39, 174, 96}
\definecolor{failred}{RGB}{192, 57, 43}
\definecolor{pendorange}{RGB}{211, 84, 0}

\hypersetup{
    colorlinks=true,
    linkcolor=secondarycolor,
    urlcolor=primarycolor,
    citecolor=primarycolor
}

% --- Stile Elenchi (Gestione esplicita fino a 3 livelli) ---
\setlist[itemize]{topsep=4pt, itemsep=3pt, parsep=0pt}
\setlist[itemize,1]{
    label={\color{accentcolor}\small$\blacktriangleright$},
    leftmargin=1.5em
}
\setlist[itemize,2]{
    label={\color{primarycolor}\small$\bullet$},
    topsep=2pt,
    itemsep=2pt,
    leftmargin=1.4em
}
\setlist[itemize,3]{
    label={\color{mutedgray}\footnotesize$\triangleright$},
    topsep=2pt,
    itemsep=2pt,
    leftmargin=1.3em
}

\setlist[enumerate]{topsep=4pt, itemsep=3pt, parsep=0pt}
\setlist[enumerate,1]{
    label={\color{primarycolor}\bfseries\arabic*.},
    leftmargin=1.6em
}
\setlist[enumerate,2]{
    label={\color{secondarycolor}\bfseries\alph*)},
    topsep=2pt,
    itemsep=2pt,
    leftmargin=1.5em
}
\setlist[enumerate,3]{
    label={\color{mutedgray}\roman*.},
    topsep=2pt,
    itemsep=2pt,
    leftmargin=1.4em
}

% --- Stile Didascalie ---
\captionsetup{
    font={small, color=secondarycolor},
    labelfont={bf, color=primarycolor},
    labelsep=endash,
    skip=8pt
}

% --- Gerarchia Titoli (Chapter -> Section -> Subsection -> Subsubsection) ---
\titleformat{\chapter}[hang]
  {\normalfont\Large\bfseries\color{secondarycolor}}
  {\colorbox{primarycolor}{\color{white}\hspace{6pt}\thechapter\hspace{6pt}}}
  {0.8em}
  {}
  [{\vspace{4pt}\color{primarycolor}\titlerule[1.2pt]}]
\titlespacing*{\chapter}{0pt}{-15pt}{18pt}

\titleformat{\section}
  {\normalfont\large\bfseries\color{primarycolor}}
  {{\color{accentcolor}\rule[-0.15em]{2.5pt}{1.1em}}\hspace{0.5em}\thesection}
  {0.7em}
  {}
\titlespacing*{\section}{0pt}{14pt}{6pt}

\titleformat{\subsection}
  {\normalfont\normalsize\bfseries\color{secondarycolor}}
  {\thesubsection}
  {0.7em}
  {}
\titlespacing*{\subsection}{0pt}{10pt}{4pt}

\titleformat{\subsubsection}
  {\normalfont\small\bfseries\color{mutedgray}}
  {\textcolor{primarycolor}{\thesubsubsection}}
  {0.6em}
  {\MakeUppercase}
\titlespacing*{\subsubsection}{0pt}{8pt}{2pt}

% --- Metadati Configurabili ---
\newcommand{\@doctype}{Document Title}
\newcommand{\@subtitle}{}
\newcommand{\@docversion}{1.0}
\newcommand{\@docdate}{\today}
\newcommand{\@projectname}{Project Name}
\newcommand{\@logofile}{}
\newcommand{\@repourl}{}

% Gerarchia Organizzativa (5 livelli tutti opzionali)
\newcommand{\@organization}{}
\newcommand{\@suborganization}{}
\newcommand{\@subsuborganization}{}
\newcommand{\@subsubsuborganization}{}
\newcommand{\@subsubsubsuborganization}{}

\newcommand{\doctype}[1]{\renewcommand{\@doctype}{#1}}
\newcommand{\subtitle}[1]{\renewcommand{\@subtitle}{#1}}
\newcommand{\docversion}[1]{\renewcommand{\@docversion}{#1}}
\newcommand{\docdate}[1]{\renewcommand{\@docdate}{#1}}
\newcommand{\projectname}[1]{\renewcommand{\@projectname}{#1}}
\newcommand{\logofile}[1]{\renewcommand{\@logofile}{#1}}
\newcommand{\repourl}[1]{\renewcommand{\@repourl}{#1}}

\newcommand{\organization}[1]{\renewcommand{\@organization}{#1}}
\newcommand{\suborganization}[1]{\renewcommand{\@suborganization}{#1}}
\newcommand{\subsuborganization}[1]{\renewcommand{\@subsuborganization}{#1}}
\newcommand{\subsubsuborganization}[1]{\renewcommand{\@subsubsuborganization}{#1}}
\newcommand{\subsubsubsuborganization}[1]{\renewcommand{\@subsubsubsuborganization}{#1}}

% --- Intestazioni e Piè di pagina ---
\pagestyle{fancy}
\fancyhf{}
\fancyhead[L]{\footnotesize\color{mutedgray}\textbf{\color{secondarycolor}\@doctype}\ $\cdot$\ \@projectname}
\fancyhead[R]{\footnotesize\color{mutedgray}\if\relax\detokenize\expandafter{\@organization}\relax \@subtitle \else \@organization \fi}
\fancyfoot[L]{\footnotesize\color{mutedgray}\@projectname}
\fancyfoot[R]{\footnotesize\color{mutedgray}Pagina \textbf{\color{secondarycolor}\thepage}}
\renewcommand{\headrulewidth}{0.4pt}
\renewcommand{\footrulewidth}{0.4pt}
\renewcommand{\headrule}{\setlength{\parskip}{0pt}\vskip -6pt\hbox to\headwidth{\color{rulegray}\leaders\hrule height \headrulewidth\hfill}}
\renewcommand{\footrule}{\setlength{\parskip}{0pt}\hbox to\headwidth{\color{rulegray}\leaders\hrule height \footrulewidth\hfill}\vskip 2pt}
\assignpagestyle{\chapter}{fancy}

% --- Frontespizio Definitivo ---
\newcommand{\makedoctitle}{%
    \newgeometry{top=1.5cm, bottom=1.5cm, left=2.4cm, right=2.4cm}
    \begin{titlepage}
        \thispagestyle{empty}
        \setlength{\parskip}{0pt}
        
        \noindent
        {\color{primarycolor}\vrule width 4pt}%
        \hspace{1.4em}%
        \begin{minipage}[t][0.98\textheight][s]{\dimexpr\textwidth-4pt-1.4em\relax}
            \raggedright
            
            % 1. TESTATA ORGANIZZATIVA + LINEA A TUTTA LARGHEZZA
            \if\relax\detokenize\expandafter{\@organization}\relax\else
                {\small\bfseries\color{secondarycolor}\MakeUppercase{\@organization}}\par\vspace{3pt}
            \fi
            \if\relax\detokenize\expandafter{\@suborganization}\relax\else
                {\small\bfseries\color{primarycolor}\@suborganization}\par\vspace{3pt}
            \fi
            \if\relax\detokenize\expandafter{\@subsuborganization}\relax\else
                {\footnotesize\color{secondarycolor}\@subsuborganization}\par\vspace{2pt}
            \fi
            \if\relax\detokenize\expandafter{\@subsubsuborganization}\relax\else
                {\footnotesize\color{mutedgray}\@subsubsuborganization}\par\vspace{2pt}
            \fi
            \if\relax\detokenize\expandafter{\@subsubsubsuborganization}\relax\else
                {\footnotesize\bfseries\color{accentcolor}\@subsubsubsuborganization}
            \fi
            \par\nointerlineskip\vspace{8pt}
            {\color{rulegray}\rule{\linewidth}{0.8pt}}
            
            \vspace*{\fill}
            
            % 2. CORPO CENTRALE: Logo a sinistra + Tipo (letter-spaced), Titolo e Sottotitolo
            \if\relax\detokenize\expandafter{\@logofile}\relax
                {\small\bfseries\color{primarycolor}\textls[120]{\MakeUppercase{\@doctype}}}
                \par\vspace{6pt}
                {\fontsize{34}{40}\selectfont\bfseries\color{secondarycolor}\@projectname}
                \if\relax\detokenize\expandafter{\@subtitle}\relax
                \else
                    \par\vspace{8pt}
                    {\large\color{mutedgray}\@subtitle}
                \fi
            \else
                \noindent
                \begin{minipage}[c]{2.8cm}
                    \includegraphics[width=2.8cm, height=3.2cm, keepaspectratio]{\@logofile}
                \end{minipage}%
                \hspace{1.2em}%
                \begin{minipage}[c]{\dimexpr\linewidth-2.8cm-1.2em\relax}
                    \raggedright
                    {\footnotesize\bfseries\color{primarycolor}\textls[120]{\MakeUppercase{\@doctype}}}
                    \par\vspace{5pt}
                    {\fontsize{28}{34}\selectfont\bfseries\color{secondarycolor}\@projectname}
                    \if\relax\detokenize\expandafter{\@subtitle}\relax
                    \else
                        \par\vspace{6pt}
                        {\normalsize\color{mutedgray}\@subtitle}
                    \fi
                \end{minipage}
            \fi
            
            \vspace*{\fill}
            
            % 3. PIEDINO: LINEA A TUTTA LARGHEZZA + Versione, Data e Repository
            {\color{rulegray}\rule{\linewidth}{0.8pt}}
            \par\vspace{8pt}
            {\footnotesize\color{mutedgray}Versione\ }\textbf{\footnotesize\color{secondarycolor}\@docversion}%
            {\footnotesize\color{rulegray}\hspace{12pt}$\vert$\hspace{12pt}}%
            {\footnotesize\color{mutedgray}\@docdate}%
            \if\relax\detokenize\expandafter{\@repourl}\relax\else
                {\footnotesize\color{rulegray}\hspace{12pt}$\vert$\hspace{12pt}}%
                {\footnotesize\color{mutedgray}Repository:\ }{\footnotesize\expandafter\url\expandafter{\@repourl}}%
            \fi
            
        \end{minipage}
    \end{titlepage}
    \restoregeometry
    \setcounter{page}{2}
}