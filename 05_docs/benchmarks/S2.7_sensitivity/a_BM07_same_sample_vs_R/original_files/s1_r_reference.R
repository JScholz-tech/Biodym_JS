# S1 - PRCC and Spearman on bioDYM's BX08 MC sample with the established R implementation
# (package 'sensitivity', Iooss et al., CRAN): pcc(X, y, rank = TRUE) = PRCC.
.libPaths(c(file.path(getwd(), "Rlib"), .libPaths()))
suppressMessages(library(sensitivity))
d <- read.csv("bx08_mc.csv")
X <- d[, c("A", "B", "C")]
p <- pcc(X, d$Y, rank = TRUE, nboot = 1000, conf = 0.95)
sp <- sapply(c("A", "B", "C", "Noise"), function(v) cor(d[[v]], d$Y, method = "spearman"))
out <- data.frame(input = c("A", "B", "C"), prcc_R = p$PRCC$original,
                  ci_low = p$PRCC[["min. c.i."]], ci_high = p$PRCC[["max. c.i."]],
                  spearman_R = sp[c("A", "B", "C")])
out <- rbind(out, data.frame(input = "Noise", prcc_R = NA, ci_low = NA, ci_high = NA, spearman_R = sp["Noise"]))
write.csv(out, "s1_r_results.csv", row.names = FALSE)
cat("sensitivity", as.character(packageVersion("sensitivity")), "| R", R.version.string, "\n")
print(out, digits = 15)
