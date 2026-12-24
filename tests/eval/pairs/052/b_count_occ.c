int count_occ(int a[], int n, int x)
{
  int c = 0;
  int i;
  for (i = 1; i < n; i++)
  {
    if (a[i] == x)
      c++;
  }

  return c;
}


