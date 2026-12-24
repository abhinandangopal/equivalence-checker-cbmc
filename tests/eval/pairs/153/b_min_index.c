int min_index(int a[], int n)
{
  int best = 0;
  int i;
  if (0 >= n)
    return -1;
  for (i = 1; n > i; i++)
  {
    if (a[best] > a[i])
      best = i;
  }

  return best;
}


