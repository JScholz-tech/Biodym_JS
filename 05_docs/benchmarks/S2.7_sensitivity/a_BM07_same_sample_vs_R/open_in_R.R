# Open the BM07 sample in R and look at the result of the R package sensitivity.
# R 4.4.1: in RStudio or the R GUI, set the working directory to this folder and run  source("open_in_R.R"),
# or in a terminal:  "C:/Program Files/R/R-4.4.1/bin/Rscript.exe" open_in_R.R  (the plot then goes to Rplots.pdf).
lib <- "C:/Users/Johannes/Nextcloud/BioDYM/external_tools/biodym_benchmarks/04_Sensitivity/Rlib"
if (dir.exists(lib)) .libPaths(c(lib, .libPaths()))  # local copy of sensitivity 1.31.0
library(sensitivity)                                 # otherwise: install.packages("sensitivity")
d <- read.csv("monte_carlo_sample.csv")              # 5,000 runs of BM07: inputs A, B, C, Noise; output Y
p <- pcc(d[, c("A", "B", "C")], d$Y, rank = TRUE, nboot = 1000)
print(p)                                             # PRCC with bootstrap confidence intervals
print(sapply(c("A", "B", "C", "Noise"), function(v) cor(d[[v]], d$Y, method = "spearman")))
plot(p)                                              # PRCC per input
