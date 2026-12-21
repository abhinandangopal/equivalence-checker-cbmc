/* res = a x b, square matrices */
void matmul(int n, int a[n][n], int b[n][n], int res[n][n]) {
    for (int i = 0; i < n; i++)
        for (int j = 0; j < n; j++) {
            res[i][j] = 0;
            for (int k = 0; k < n; k++)
                res[i][j] += a[i][k] * b[k][j];
        }
}
